"""
services/mix_engine.py
======================
El motor de la consola: dos decks, crossfader, tempo y transiciones. Sin Qt: recibe
pedidos y devuelve audio, así que se puede probar sin parlantes, midiendo la señal.

Todo avanza en porciones fijas de ``HOP`` frames. Dentro de una porción el tempo no
cambia, y eso es lo que mantiene a los dos decks en fase durante una rampa: los dos
leen el mismo tempo en el mismo momento.

Se escribe desde la interfaz y se lee desde el hilo de audio. Los valores simples se
asignan de una vez, y lo que cambia varias cosas juntas toma ``lock``.
"""

import math
import threading
from dataclasses import dataclass
from typing import Optional

import numpy as np

from services.beatgrid_service import BeatGrid

SAMPLE_RATE = 44100
HOP = 1024
_GRAIN = HOP * 2
_WINDOW = np.hanning(_GRAIN + 1)[:-1].astype(np.float32)[:, None]
_SEARCH = 256              # cuánto puede correrse una porción para empalmar bien
_SEARCH_STEP = 4           # se compara en una señal reducida: es lo que más cuesta
_BASS_HZ = 180.0
_BASS_SECTIONS = 2         # un filtro de orden 4
_TARGET_RMS = 0.18         # para que los dos temas suenen parejo
_MAX_TRIM = 2.0
# Cuánto puede acelerarse o frenarse para acomodar un corrimiento: entre parado y el
# doble. Con poco margen el tema alcanzaba tarde a la mano, y al soltar seguía corriéndose.
_MAX_BEND = 1.0
_SHIFT_AS_JUMP_SECONDS = 0.25  # más que esto pendiente ya no es acomodar: se salta
_HEADROOM = 0.8
_LIMIT_FROM = 0.8

MODE_RAMP = "ramp"
MODE_CUT = "cut"
# Un corte junta los dos temas sólo lo justo: con tempos distintos, más que esto zapatea.
CUT_BEATS = 2.0


_bass_filter = None


def _prepare_bass_filter():
    """scipy tarda más de un segundo en cargar: se importa recién al usar un deck, no
    al abrir la app. ``Deck.load`` lo llama antes de que empiece a sonar nada, así que
    nunca lo paga el hilo de audio."""
    global _bass_filter
    if _bass_filter is None:
        from scipy.signal import butter, sosfilt  # noqa: PLC0415
        sos = butter(4, _BASS_HZ, btype="high", fs=SAMPLE_RATE, output="sos")
        _bass_filter = lambda block, state: sosfilt(sos, block, axis=0, zi=state)  # noqa: E731
    return _bass_filter


def _soft_limit(x: np.ndarray) -> np.ndarray:
    """Lineal hasta ``_LIMIT_FROM``; arriba se curva sin pasar de 1."""
    magnitude = np.abs(x)
    over = magnitude > _LIMIT_FROM
    if not over.any():
        return x
    room = 1.0 - _LIMIT_FROM
    curved = _LIMIT_FROM + room * np.tanh((magnitude[over] - _LIMIT_FROM) / room)
    result = x.copy()
    result[over] = np.sign(x[over]) * curved
    return result


def fold_factor(bpm: float, target: float) -> float:
    """Por cuánto multiplicar ``bpm`` para acercarlo a ``target``: 0,5, 1 o 2. Un tema
    de 75 mezcla con uno de 150 como si tocara el doble de golpes."""
    if bpm <= 0 or target <= 0:
        return 1.0
    return min((0.5, 1.0, 2.0), key=lambda f: abs(math.log(bpm * f / target)))


class Deck:
    def __init__(self, sample_rate: int = SAMPLE_RATE):
        self.sample_rate = sample_rate
        self.samples: Optional[np.ndarray] = None
        self.grid: Optional[BeatGrid] = None
        self.position = 0.0        # frames del tema
        self.cue = 0.0
        self.playing = False
        self.rate = 1.0
        self.nudge = 0.0           # empujón momentáneo, en proporción del tempo
        self.bend = 0.0            # frames que faltan correr, sonando, sin cortar el audio
        self.keylock = True
        self.bass_on = True
        self.fold = 1.0
        self.trim = 1.0
        self._overlap = np.zeros((HOP, 2), dtype=np.float32)
        self._last_end: Optional[int] = None
        self._bass_state = np.zeros((_BASS_SECTIONS, 2, 2), dtype=np.float64)
        self._bass_gain = 1.0
        self._gain = 0.0

    # --- carga y posición -----------------------------------------------------------

    def load(self, samples: np.ndarray, grid: Optional[BeatGrid]):
        _prepare_bass_filter()
        self.playing = False
        self.samples = samples
        self.grid = grid
        self.rate = 1.0
        self.nudge = 0.0
        self.fold = 1.0
        rms = float(np.sqrt(np.mean(np.square(samples[:: 16])))) if samples.size else 0.0
        self.trim = min(_MAX_TRIM, _TARGET_RMS / rms) if rms > 1e-5 else 1.0
        self.cue = (grid.first_beat * self.sample_rate) if grid else 0.0
        self.seek(self.cue)

    @property
    def loaded(self) -> bool:
        return self.samples is not None

    @property
    def length(self) -> int:
        return 0 if self.samples is None else self.samples.shape[0]

    @property
    def native_bpm(self) -> Optional[float]:
        return self.grid.bpm if self.grid else None

    @property
    def effective_bpm(self) -> Optional[float]:
        """El tempo al que suena, contando los golpes que realmente toca."""
        return self.grid.bpm * self.rate if self.grid else None

    def seek(self, frames: float):
        self.position = float(min(max(frames, 0.0), max(self.length - 1, 0)))
        self.bend = 0.0
        self._reset_stretch()
        self._gain = 0.0    # entra con un fundido mínimo: si no, un salto se oye como un clic

    def _reset_stretch(self):
        self._overlap[:] = 0.0
        self._last_end = None

    def seconds(self) -> float:
        return self.position / self.sample_rate

    def target_seconds(self) -> float:
        """Dónde va a estar cuando termine de acomodarse: lo que se dibuja bajo la mano."""
        return (self.position + self.bend) / self.sample_rate

    def beat_position(self) -> Optional[float]:
        return self.grid.beat_at(self.seconds()) if self.grid else None

    # --- render ---------------------------------------------------------------------

    def render_hop(self, target_gain: float) -> np.ndarray:
        """``HOP`` frames ya con ganancia y graves aplicados. Siempre avanza exacto
        ``rate * HOP``: lo que se acomoda para empalmar nunca se acumula."""
        rate = self.rate * (1.0 + self.nudge)
        if self.bend:
            limit = rate * HOP * _MAX_BEND
            step = max(-limit, min(limit, self.bend))
            self.bend -= step
            rate += step / HOP
        if self.keylock:
            out = self._hop_keylock(rate)
        else:
            out = self._hop_vinyl(rate)
        self.position += rate * HOP
        if self.position >= self.length - 1:
            self.position = float(max(self.length - 1, 0))
            self.playing = False

        # Filtra siempre, aunque no se use: así cortar los graves no arranca de cero.
        without_bass, self._bass_state = _prepare_bass_filter()(out, self._bass_state)
        target_bass = 1.0 if self.bass_on else 0.0
        bass = np.linspace(self._bass_gain, target_bass, HOP, dtype=np.float32)[:, None]
        self._bass_gain = target_bass
        out = out * bass + without_bass.astype(np.float32) * (1.0 - bass)

        gain = np.linspace(self._gain, target_gain, HOP, dtype=np.float32)[:, None]
        self._gain = target_gain
        return out * gain * self.trim

    def _read(self, start: int, count: int) -> np.ndarray:
        """``count`` frames desde ``start``, con silencio fuera del tema."""
        block = np.zeros((count, 2), dtype=np.float32)
        begin = max(start, 0)
        end = min(start + count, self.length)
        if end > begin:
            block[begin - start:end - start] = self.samples[begin:end]
        return block

    def _hop_vinyl(self, rate: float) -> np.ndarray:
        """Sin keylock: leer más rápido sube el tono, como un disco."""
        self._reset_stretch()
        points = self.position + rate * np.arange(HOP, dtype=np.float64)
        base = np.floor(points).astype(np.int64)
        start = int(base[0])
        block = self._read(start, int(base[-1]) - start + 2)
        frac = (points - base).astype(np.float32)[:, None]
        index = base - start
        return block[index] * (1.0 - frac) + block[index + 1] * frac

    def _hop_keylock(self, rate: float) -> np.ndarray:
        """Cambia el tempo sin tocar el tono, solapando porciones del audio original
        (WSOLA). Con ``rate`` 1 lo reconstruye exacto."""
        # El centro de la porción es el que tiene que coincidir con el tema.
        nominal = int(round(self.position + (rate - 1.0) * HOP))
        start = nominal
        if abs(rate - 1.0) > 1e-6 and self._last_end is not None:
            start = nominal + self._best_offset(nominal)
        grain = self._read(start, _GRAIN) * _WINDOW
        out = self._overlap + grain[:HOP]
        self._overlap = grain[HOP:].copy()
        self._last_end = start + HOP
        return out

    def _best_offset(self, nominal: int) -> int:
        """Dónde empalma mejor con lo que ya sonó, cerca de donde debería ir."""
        step = _SEARCH_STEP
        # Lo que seguiría naturalmente a la porción anterior.
        reference = self._read(self._last_end, HOP)[::step].sum(axis=1)
        window = self._read(nominal - _SEARCH, HOP + 2 * _SEARCH)[::step].sum(axis=1)
        if not np.any(reference):
            return 0
        scores = np.correlate(window, reference, mode="valid")
        return int(np.argmax(scores)) * step - _SEARCH


@dataclass
class TransitionState:
    outgoing: int
    incoming: int
    mode: str
    beats: float
    start_bpm: float
    end_bpm: float
    done: float = 0.0


@dataclass(frozen=True)
class PhaseReading:
    offset_ms: float        # + es que B va adelantado
    tempo_gap: float        # proporción entre tempos; 0 es que no se separan
    bpm: float = 0.0        # tempo de A, para decir la diferencia en BPM


class MixEngine:
    def __init__(self, sample_rate: int = SAMPLE_RATE):
        self.sample_rate = sample_rate
        self.decks = (Deck(sample_rate), Deck(sample_rate))
        self.crossfader = 0.0      # 0 es A, 1 es B
        self.master = 1.0
        self.synced = False
        self.master_bpm: Optional[float] = None
        self.lock = threading.RLock()
        self.transition: Optional[TransitionState] = None
        self._armed: Optional[dict] = None
        self._last_mix: Optional[dict] = None
        self._pending = np.zeros((0, 2), dtype=np.float32)
        self.frames_rendered = 0

    # --- pedidos de la interfaz -----------------------------------------------------

    def is_active(self) -> bool:
        return any(d.playing for d in self.decks) or self._armed is not None

    def set_tempo(self, index: int, bpm: float):
        """Cambia el tempo de un deck; con sync, el de los dos."""
        with self.lock:
            deck = self.decks[index]
            if not deck.grid or bpm <= 0:
                return
            if self.synced:
                self.master_bpm = bpm
                self._apply_master()
            else:
                deck.rate = bpm / deck.grid.bpm

    def sync(self, follower: int = 1) -> bool:
        """Lleva un deck al tempo del otro y alinea sus beats."""
        with self.lock:
            leader, other = self.decks[1 - follower], self.decks[follower]
            if not leader.grid or not other.grid:
                return False
            self.master_bpm = leader.grid.bpm * leader.rate
            leader.fold = 1.0
            other.fold = fold_factor(other.grid.bpm, self.master_bpm)
            self.synced = True
            self._apply_master()
            self.align(follower)
            return True

    def unsync(self):
        with self.lock:
            self.synced = False
            self.master_bpm = None

    def _apply_master(self):
        for deck in self.decks:
            if deck.grid and self.master_bpm:
                deck.rate = self.master_bpm / (deck.grid.bpm * deck.fold)

    def align(self, follower: int = 1):
        """Corre al seguidor lo mínimo para que sus beats caigan con los del otro."""
        with self.lock:
            leader, other = self.decks[1 - follower], self.decks[follower]
            if not leader.grid or not other.grid:
                return
            # En golpes que se tocan: un tema a mitad de tiempo toca dos por cada uno suyo.
            leader_beat = leader.beat_position() * leader.fold
            other_beat = other.beat_position() * other.fold
            shift = ((leader_beat - other_beat + 0.5) % 1.0) - 0.5
            other.seek(other.position + shift / other.fold * other.grid.period * self.sample_rate)

    def jump(self, index: int, seconds: float):
        """Ir a un punto marcado. Parado, ahí va a entrar. Sonando en sync con el otro,
        cae en la misma parte del beat en la que estaba: si no, se rompería la fase."""
        with self.lock:
            deck, other = self.decks[index], self.decks[1 - index]
            frames = seconds * self.sample_rate
            if not deck.playing:
                deck.cue = frames
            elif self.synced and other.playing and deck.grid and other.grid:
                current = deck.grid.beat_at(deck.seconds())
                target = deck.grid.beat_at(seconds)
                offset = ((current - target) * deck.fold % 1.0) / deck.fold
                frames = deck.grid.time_of(target + offset) * self.sample_rate
            deck.seek(frames)

    def shift(self, index: int, frames: float):
        """Corre el tema lo que se pidió a mano. Parado se mueve y ahí va a entrar. Sonando
        y si es poco, se acelera o frena un instante: no se corta y se oye como empujar un
        disco."""
        with self.lock:
            deck = self.decks[index]
            if not deck.loaded:
                return
            if not deck.playing:
                deck.seek(deck.position + frames)
                deck.cue = deck.position
            elif abs(deck.bend + frames) >= _SHIFT_AS_JUMP_SECONDS * self.sample_rate:
                deck.seek(deck.position + deck.bend + frames)
            else:
                deck.bend += frames

    def play_together(self, playing: bool):
        """Arranca o para los dos en la misma porción de audio: es lo que permite
        dejarlos empatados con el clic en cada onda y que sigan así al darle play."""
        with self.lock:
            for deck in self.decks:
                if deck.loaded:
                    deck.playing = playing
            if not playing:
                self.cancel_transition()

    def set_keylock(self, index: int, enabled: bool):
        with self.lock:
            deck = self.decks[index]
            deck.keylock = enabled
            deck._reset_stretch()

    def phase(self) -> Optional[PhaseReading]:
        """Cuánto se pisan los golpes de los dos decks, si están sonando los dos."""
        # Con el candado: entre un deck y el otro, el hilo de audio podría avanzar una
        # porción, y se leería como un desfase que no existe.
        with self.lock:
            a, b = self.decks
            if not (a.playing and b.playing and a.grid and b.grid):
                return None
            fold = fold_factor(b.grid.bpm * b.rate, a.grid.bpm * a.rate)
            beat_a = a.beat_position()
            beat_b = b.beat_position() * fold
            diff = ((beat_b - beat_a + 0.5) % 1.0) - 0.5
            # Sin el empujón: es momentáneo, no una diferencia de tempo.
            bpm_a = a.grid.bpm * a.rate
            bpm_b = b.grid.bpm * b.rate * fold
            return PhaseReading(diff * 60000.0 / bpm_a, (bpm_b - bpm_a) / bpm_a, bpm_a)

    def start_transition(self, outgoing: int, beats: float, mode: str = MODE_RAMP,
                         quantize: float = 4.0) -> bool:
        """Prepara el pase: entra en el próximo múltiplo de ``quantize`` beats del tema
        que suena, desde donde esté parado el otro."""
        with self.lock:
            out_deck, in_deck = self.decks[outgoing], self.decks[1 - outgoing]
            if not (out_deck.grid and in_deck.grid and out_deck.playing):
                return False
            self.transition = None
            start_beat = max(in_deck.grid.beat_at(in_deck.position / self.sample_rate), 0.0)
            current = out_deck.beat_position()
            self._armed = {
                "outgoing": outgoing, "beats": beats, "mode": mode,
                "at_beat": math.floor(current / quantize + 1e-6) * quantize + quantize,
                "in_beat": float(round(start_beat)),
            }
            self._last_mix = {**self._armed, "out_rate": out_deck.rate}
            return True

    def replay(self, lead_beats: float = 8.0) -> bool:
        """Vuelve a un poco antes de la entrada y repite la misma transición, para
        escucharla de nuevo tal cual."""
        with self.lock:
            mix = self._last_mix
            if not mix:
                return False
            out_deck, in_deck = self.decks[mix["outgoing"]], self.decks[1 - mix["outgoing"]]
            self.transition = None
            self.synced = False
            self.master_bpm = None
            in_deck.playing = False
            in_deck.bass_on = True
            out_deck.bass_on = True
            out_deck.fold = in_deck.fold = 1.0
            in_deck.rate = 1.0
            out_deck.rate = mix["out_rate"]
            out_deck.seek(out_deck.grid.time_of(mix["at_beat"] - lead_beats) * self.sample_rate)
            out_deck.playing = True
            self.crossfader = float(mix["outgoing"])
            self._armed = {k: mix[k] for k in ("outgoing", "beats", "mode", "at_beat", "in_beat")}
            return True

    def cancel_transition(self):
        with self.lock:
            self._armed = None
            self.transition = None
            for deck in self.decks:
                deck.bass_on = True

    def mix_direction(self) -> Optional[tuple]:
        """(sale, entra) de la transición preparada o en curso."""
        if self._armed:
            return self._armed["outgoing"], 1 - self._armed["outgoing"]
        if self.transition:
            return self.transition.outgoing, self.transition.incoming
        return None

    def transition_progress(self) -> Optional[float]:
        state = self.transition
        return min(state.done / state.beats, 1.0) if state and state.beats else None

    def armed_beats_left(self) -> Optional[float]:
        armed = self._armed
        if not armed:
            return None
        current = self.decks[armed["outgoing"]].beat_position()
        return max(armed["at_beat"] - current, 0.0) if current is not None else None

    # --- render ---------------------------------------------------------------------

    def render(self, frames: int) -> np.ndarray:
        """``(frames, 2)`` listos para el dispositivo."""
        while self._pending.shape[0] < frames:
            self._pending = np.concatenate((self._pending, self._render_hop()))
        out, self._pending = self._pending[:frames], self._pending[frames:]
        return out

    def _render_hop(self) -> np.ndarray:
        with self.lock:
            self._maybe_launch()
            self._advance_transition()
            theta = self.crossfader * math.pi / 2
            gains = (math.cos(theta), math.sin(theta))
            mix = np.zeros((HOP, 2), dtype=np.float32)
            for deck, gain in zip(self.decks, gains):
                if deck.playing and deck.loaded:
                    mix += deck.render_hop(gain)
                else:
                    deck._gain = 0.0
            self.frames_rendered += HOP
        return _soft_limit(mix * self.master * _HEADROOM)

    def _maybe_launch(self):
        armed = self._armed
        if not armed:
            return
        out_deck = self.decks[armed["outgoing"]]
        if not out_deck.playing:
            self._armed = None
            return
        current = out_deck.beat_position()
        # Se lanza antes de pasarse, en la porción en la que cae el beat.
        step = out_deck.rate * HOP / self.sample_rate / out_deck.grid.period
        if current + step < armed["at_beat"]:
            return
        self._armed = None
        in_index = 1 - armed["outgoing"]
        in_deck = self.decks[in_index]
        start_bpm = out_deck.grid.bpm * out_deck.rate
        in_deck.fold = fold_factor(in_deck.grid.bpm, start_bpm)
        out_deck.fold = 1.0
        end_bpm = in_deck.grid.bpm * in_deck.fold

        self.synced = armed["mode"] == MODE_RAMP
        self.master_bpm = start_bpm
        if armed["mode"] == MODE_RAMP:
            self._apply_master()
        else:
            in_deck.rate = 1.0
        # Falta menos de una porción para el beat: el que entra arranca antes su golpe
        # por ese mismo tiempo, así caen juntos y no al borde de la porción.
        seconds_left = (armed["at_beat"] - current) * out_deck.grid.period / out_deck.rate
        target = in_deck.grid.time_of(armed["in_beat"]) - seconds_left * in_deck.rate
        in_deck.seek(target * self.sample_rate)
        in_deck.playing = True
        in_deck.bass_on = armed["mode"] == MODE_CUT
        out_deck.bass_on = True
        self.transition = TransitionState(armed["outgoing"], in_index, armed["mode"],
                                          armed["beats"], start_bpm, end_bpm)
        self.crossfader = float(armed["outgoing"])

    def _advance_transition(self):
        state = self.transition
        if state is None:
            return
        out_deck, in_deck = self.decks[state.outgoing], self.decks[state.incoming]
        bpm = self.master_bpm if state.mode == MODE_RAMP else out_deck.grid.bpm * out_deck.rate
        state.done += HOP / self.sample_rate * bpm / 60.0
        progress = min(state.done / state.beats, 1.0)

        if state.mode == MODE_RAMP:
            self.master_bpm = state.start_bpm + (state.end_bpm - state.start_bpm) * progress
            self._apply_master()
            # A mitad de camino se cambian los graves: dos bajos juntos es lo que más
            # se siente como un choque.
            swapped = progress >= 0.5
            in_deck.bass_on = swapped
            out_deck.bass_on = not swapped

        # Curva en S: arranca y termina suave.
        curve = progress * progress * (3.0 - 2.0 * progress)
        self.crossfader = curve if state.outgoing == 0 else 1.0 - curve

        if progress >= 1.0:
            out_deck.playing = False
            out_deck.bass_on = True
            in_deck.bass_on = True
            out_deck.rate = 1.0
            out_deck.fold = 1.0
            in_deck.fold = 1.0
            in_deck.rate = 1.0
            self.synced = False
            self.master_bpm = None
            self.crossfader = float(state.incoming)
            self.transition = None

"""Recomendaciones: qué se le pide a cada fuente y qué se termina mostrando."""

import pytest

from services.recommendation_service import (
    MAX_SECONDS, Recommendation, RecommendationService, SOUNDCLOUD, Seed, YOUTUBE,
    clean_artist, not_owned, related_on_youtube, search_query, song_key,
    versions_on_soundcloud, youtube_id,
)

VIDEO = "C6V_NyTF3Q0"
SEED = Seed("Rave Therapy", "Maddix", f"https://music.youtube.com/watch?v={VIDEO}")


def _entry(video, title="Tema", uploader="Artista", duration=200):
    return {"id": video, "title": title, "uploader": uploader, "duration": duration,
            "url": f"https://music.youtube.com/watch?v={video}"}


def _rec(url="https://x/1", title="Tema", artist="Artista", source=YOUTUBE):
    return Recommendation(url, title, artist, source, 200)


class TestReadingTheSong:
    @pytest.mark.parametrize("url, esperado", [
        ("https://music.youtube.com/watch?v=C6V_NyTF3Q0", VIDEO),
        ("https://www.youtube.com/watch?list=RD&v=C6V_NyTF3Q0", VIDEO),
        ("https://youtu.be/C6V_NyTF3Q0?t=4", VIDEO),
        ("https://soundcloud.com/a/b", None),
        ("C:/musica/a.mp3", None),
        ("", None),
        (None, None),
    ])
    def test_youtube_id(self, url, esperado):
        assert youtube_id(url) == esperado

    def test_channel_suffix_is_not_part_of_the_artist(self):
        assert clean_artist("Maxx - Topic") == "Maxx"

    @pytest.mark.parametrize("title, artist, esperado", [
        ("Rave Therapy", "Maddix", "Maddix Rave Therapy"),
        ("Get A Way", "Maxx - Topic", "Maxx Get A Way"),
        # El título ya nombra al artista; el canal no suma.
        ("The Persuader - Djurgårdsbron", "Free is in Da House", "The Persuader - Djurgårdsbron"),
        ("Tema (Official Video)", "Artista", "Artista Tema"),
        ("Tema [Lyric Video]_KLICKAUD", "Artista", "Artista Tema"),
        ("Tema (Dub Remix)", "Artista", "Artista Tema (Dub Remix)"),
    ])
    def test_search_query(self, title, artist, esperado):
        assert search_query(Seed(title, artist)) == esperado


class TestSameSong:
    @pytest.mark.parametrize("a, b", [
        (("Maddix", "Rave Therapy"), ("Maddix - Topic", "Rave Therapy")),
        (("Canal", "Maddix - Rave Therapy"), ("Canal", "Rave Therapy Maddix")),
        (("Maddix", "Rave Therapy (Official Video)"), ("MADDIX", "rave therapy")),
        (("André", "Fish Go Deep"), ("Andre", "Fish Go Deep")),
        (("Maddix", "Rave Therapy (Original Mix)"), ("Maddix", "Rave Therapy")),
    ])
    def test_written_differently(self, a, b):
        assert song_key(*a) == song_key(*b)

    def test_a_remix_is_another_song(self):
        assert song_key("A", "Tema") != song_key("A", "Tema (Dub Remix)")


class TestYouTube:
    def test_it_asks_for_the_radio_of_the_song(self):
        pedidos = []

        def fetch(url, limit):
            pedidos.append(url)
            return [_entry(VIDEO), _entry("otroVideo01")]

        resultado = related_on_youtube(SEED, fetch)
        assert f"list=RDAMVM{VIDEO}" in pedidos[0]
        assert [r.url for r in resultado] == ["https://music.youtube.com/watch?v=otroVideo01"]

    def test_a_local_file_is_searched_first(self):
        pedidos = []

        def fetch(url, limit):
            pedidos.append(url)
            return [_entry("hallado0001")] if url.startswith("ytsearch1:") else [_entry("otroVideo01")]

        resultado = related_on_youtube(Seed("Tema", "Artista", "C:/m/a.mp3"), fetch)
        assert pedidos[0] == "ytsearch1:Artista Tema"
        assert "list=RDAMVMhallado0001" in pedidos[1]
        assert len(resultado) == 1

    def test_nothing_found_is_not_an_error(self):
        assert related_on_youtube(Seed("Tema", "Artista"), lambda url, limit: []) == []

    def test_it_falls_back_to_the_other_radio(self):
        def fetch(url, limit):
            if "music.youtube" in url:
                raise RuntimeError("caída")
            return [_entry("otroVideo01")]

        assert len(related_on_youtube(SEED, fetch)) == 1

    def test_if_both_fail_the_error_is_shown(self):
        def fetch(url, limit):
            raise RuntimeError("sin red")

        with pytest.raises(RuntimeError):
            related_on_youtube(SEED, fetch)

    @pytest.mark.parametrize("duracion, queda", [
        (30, False), (59, False), (60, True), (MAX_SECONDS, True), (MAX_SECONDS + 1, False), (None, True),
    ])
    def test_previews_and_long_sets_are_left_out(self, duracion, queda):
        resultado = related_on_youtube(SEED, lambda u, l: [_entry("otroVideo01", duration=duracion)])
        assert bool(resultado) is queda

    def test_channel_suffix_is_cleaned(self):
        resultado = related_on_youtube(SEED, lambda u, l: [_entry("otroVideo01", uploader="LYNSY - Topic")])
        assert resultado[0].artist == "LYNSY"


class TestSoundCloud:
    def _entries(self):
        return [
            {"title": "Con DRM", "uploader": "Sello", "duration": 158,
             "webpage_url": "https://soundcloud.com/a/drm", "url": "https://api.soundcloud.com/1"},
            {"title": "Edit", "uploader": "DJ", "duration": 144,
             "webpage_url": "https://soundcloud.com/a/edit", "url": "https://api.soundcloud.com/2"},
            {"title": "Set de 5 horas", "uploader": "DJ", "duration": 19710,
             "webpage_url": "https://soundcloud.com/a/set", "url": "https://api.soundcloud.com/3"},
        ]

    def test_only_what_can_be_played_is_offered(self):
        probados = []

        def playable(url):
            probados.append(url)
            return "drm" not in url

        resultado = versions_on_soundcloud(SEED, lambda u, l: self._entries(), playable)
        assert [r.title for r in resultado] == ["Edit"]
        # La página real, no la de la API, que no se puede abrir ni descargar.
        assert resultado[0].url == "https://soundcloud.com/a/edit"
        assert resultado[0].source == SOUNDCLOUD
        # El set ni se pregunta: no gasta una consulta.
        assert "https://soundcloud.com/a/set" not in probados

    def test_the_search_uses_artist_and_title(self):
        pedidos = []

        def fetch(url, limit):
            pedidos.append(url)
            return []

        versions_on_soundcloud(SEED, fetch, lambda u: True)
        assert pedidos[0].endswith(":Maddix Rave Therapy") and pedidos[0].startswith("scsearch")


class TestWhatIsShown:
    def test_the_song_itself_is_left_out(self):
        assert not_owned([_rec(title="Rave Therapy", artist="Maddix - Topic")], SEED, [], 10) == []

    def test_what_you_have_is_left_out_by_link(self):
        filas = [{"source_url": "https://www.youtube.com/watch?v=otroVideo01", "title": "X", "artist": "Y"}]
        rec = _rec(url="https://music.youtube.com/watch?v=otroVideo01", title="Otro nombre")
        assert not_owned([rec], SEED, filas, 10) == []

    def test_what_you_have_is_left_out_by_name(self):
        filas = [{"source_url": "C:/m/a.mp3", "title": "Tema", "artist": "Artista"}]
        assert not_owned([_rec(title="Tema (Official Audio)")], SEED, filas, 10) == []

    def test_repeated_results_appear_once_and_order_is_kept(self):
        recs = [_rec("https://x/1", "B"), _rec("https://x/2", "A"), _rec("https://x/3", "B")]
        assert [r.url for r in not_owned(recs, SEED, [], 10)] == ["https://x/1", "https://x/2"]

    def test_the_limit_applies_after_filtering(self):
        filas = [{"source_url": "", "title": "T0", "artist": "Artista"}]
        recs = [_rec(f"https://x/{i}", f"T{i}") for i in range(5)]
        assert [r.title for r in not_owned(recs, SEED, filas, 2)] == ["T1", "T2"]


class TestCache:
    def test_coming_back_to_a_song_does_not_search_again(self):
        llamadas = []
        servicio = RecommendationService({YOUTUBE: lambda s: llamadas.append(s) or [_rec()]})
        servicio.search(YOUTUBE, SEED)
        servicio.search(YOUTUBE, SEED)
        assert len(llamadas) == 1

    def test_retrying_searches_again(self):
        llamadas = []
        servicio = RecommendationService({YOUTUBE: lambda s: llamadas.append(s) or [_rec()]})
        servicio.search(YOUTUBE, SEED)
        servicio.search(YOUTUBE, SEED, force=True)
        assert len(llamadas) == 2

    def test_a_failure_is_not_remembered(self):
        estado = {"falla": True}

        def fuente(seed):
            if estado["falla"]:
                raise RuntimeError("sin red")
            return [_rec()]

        servicio = RecommendationService({YOUTUBE: fuente})
        with pytest.raises(RuntimeError):
            servicio.search(YOUTUBE, SEED)
        estado["falla"] = False
        assert len(servicio.search(YOUTUBE, SEED)) == 1

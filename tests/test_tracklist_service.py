"""El analizador de tracklists, sin red: las fuentes se inyectan."""

import pytest

from services.tracklist_service import (
    FROM_1001, FROM_CHAPTERS, FROM_COMMENTS, FROM_DESCRIPTION, FROM_PASTED, FROM_SEARCH,
    Tracklist, TracklistEntry, TracklistService, best_comment, entries_from_chapters,
    format_time, is_1001_url, parse_1001_page, parse_1001_search, parse_line, parse_text,
    search_terms, similarity,
)

# Recortado de una página real de 1001Tracklists (diciembre de 2026).
TL_ITEM = (
    '<div id="tlp_{id}" class="tlpTog bItm tlpItem trRow{n}" data-trno="{i}" data-id="{id}">'
    '<div class="bPlay"><input id="tlp{id}_cue_seconds" type="hidden" value="{cue}" form="x">'
    '<span id="tlp{i}_tracknumber_value" class="fontXL"> {num} </span></div>'
    '<div id="tlp{i}_content" class="fontL" itemprop="tracks" itemscope="">'
    '<meta itemprop="name" content="{name}"><meta itemprop="byArtist" content="{artist}">'
    '{publisher}'
    '<span class="trackValue notranslate" id="tr_{i}">{name}</span>'
    '<span title="copy track name" class="fa fa-copy"></span></div></div>'
)
PUBLISHER = ('<meta itemprop="publisher" content="&lt;span class=&quot;blueTxt&quot;&gt;&lt;a '
             'href=&quot;/label/x&quot;&gt;GLOBAL UNDERGROUND&lt;/a&gt;&lt;/span&gt;">')


def tl_page(rows, title="Mind Against @ Zouk Tokyo, Japan 2026-12-10"):
    items = "".join(
        TL_ITEM.format(id=100 + i, n=i + 1, i=i, cue=cue, num=f"{i + 1:02d}", name=name,
                       artist=artist, publisher=PUBLISHER if label else "")
        for i, (artist, name, cue, label) in enumerate(rows)
    )
    return (f'<html><head><meta property="og:title" content="{title}"></head>'
            f'<body><div id="tlTab">{items}</div></body></html>')


TL_ROWS = [
    ("Mind Against &amp; ID", "Mind Against &amp; ID - ID", 0, False),
    ("HotLap", "HotLap - Crossing", 245, True),
    ("Luch", "Luch - Shepard&#039;s Tone", 610, False),
]

DESCRIPTION = """Grabado en vivo en Buenos Aires.

Tracklist:
00:00 Bicep - Glue
04:12 Fred again.. - Delilah (pull me out of this)
1:02:30 Kerri Chandler – Rain [MADHOUSE]

Seguinos en https://instagram.com/algo
Booking: booking@algo.com
"""


class TestReadingALine:
    @pytest.mark.parametrize("line, artist, title, start", [
        ("00:00 Bicep - Glue", "Bicep", "Glue", 0),
        ("[12:30] Bicep - Glue", "Bicep", "Glue", 750),
        ("01. Bicep - Glue", "Bicep", "Glue", None),
        ("1) 1:02:03 Bicep – Glue", "Bicep", "Glue", 3723),
        ("Bicep - Glue 4:05", "Bicep", "Glue", 245),
        ("• Bicep — Glue", "Bicep", "Glue", None),
        ("w/ Bicep - Glue", "Bicep", "Glue", None),
        ("05 - Bicep - Glue (Hammer Remix)", "Bicep", "Glue (Hammer Remix)", None),
        ("Jay-Z - Song Cry", "Jay-Z", "Song Cry", None),
        ("808 State - Pacific", "808 State", "Pacific", None),
        ("12:00 Intro", "", "Intro", 720),
    ])
    def test_the_common_ways_of_writing_it(self, line, artist, title, start):
        entry = parse_line(line, 1)
        assert (entry.artist, entry.title, entry.start) == (artist, title, start)

    def test_a_label_in_brackets_is_kept_apart(self):
        entry = parse_line("Kerri Chandler - Rain [MADHOUSE]", 1)
        assert (entry.title, entry.label) == ("Rain", "MADHOUSE")

    def test_a_version_in_brackets_is_part_of_the_title(self):
        entry = parse_line("Bicep - Glue [Hammer Remix]", 1)
        assert (entry.title, entry.label) == ("Glue [Hammer Remix]", "")

    @pytest.mark.parametrize("line", [
        "Seguinos en https://instagram.com/algo", "Booking - booking@algo.com",
        "Tracklist:", "Grabado en vivo en Buenos Aires.", "", "12:30 - 99",
    ])
    def test_what_is_not_a_track(self, line):
        assert parse_line(line, 1) is None

    def test_unidentified_tracks_are_marked(self):
        assert parse_line("ID - ID", 1).is_id
        assert not parse_line("Bicep - Glue", 1).is_id

    @pytest.mark.parametrize("seconds, text", [(0, "0:00"), (245, "4:05"), (3723, "1:02:03")])
    def test_times_read_back(self, seconds, text):
        assert format_time(seconds) == text


class TestReadingAText:
    def test_a_description_with_a_tracklist(self):
        entries = parse_text(DESCRIPTION)
        assert [e.name for e in entries] == [
            "Bicep - Glue", "Fred again.. - Delilah (pull me out of this)", "Kerri Chandler - Rain",
        ]
        assert [e.start for e in entries] == [0, 252, 3750]
        assert [e.position for e in entries] == [1, 2, 3]

    def test_a_single_song_description_is_not_a_tracklist(self):
        assert parse_text("Bicep - Glue\nOut now on Ninja Tune\nhttps://lnk.to/glue") == []

    def test_times_that_go_backwards_are_dropped_not_trusted(self):
        entries = parse_text("10:00 A - Uno\n02:00 B - Dos\n05:00 C - Tres")
        assert [e.start for e in entries] == [None, None, None]
        assert len(entries) == 3

    def test_repeated_lines_count_once(self):
        assert len(parse_text("A - Uno\nA - Uno\nB - Dos\nC - Tres")) == 3


class TestChaptersAndComments:
    def test_chapters_are_tracks(self):
        chapters = [{"title": "Bicep - Glue", "start_time": 0.0},
                    {"title": "Caribou - Sun", "start_time": 300.5},
                    {"title": "Four Tet - Baby", "start_time": 610.0}]
        entries = entries_from_chapters(chapters)
        assert [(e.artist, e.start) for e in entries] == [("Bicep", 0), ("Caribou", 300), ("Four Tet", 610)]

    def test_chapters_that_are_not_tracks_are_ignored(self):
        chapters = [{"title": t, "start_time": i * 60} for i, t in
                    enumerate(["Intro", "Parte 1", "Parte 2", "Cierre"])]
        assert entries_from_chapters(chapters) == []

    def test_the_comment_with_the_most_tracks_wins(self):
        comments = [
            {"text": "temazo el del minuto 20!!"},
            {"text": "\n".join(f"{i}:00 Artista {i} - Tema {i}" for i in range(1, 7))},
            {"text": "\n".join(f"{i}:00 Otro {i} - Cosa {i}" for i in range(1, 4))},
        ]
        assert len(best_comment(comments)) == 6

    def test_a_short_list_in_a_comment_is_not_enough(self):
        assert best_comment([{"text": "A - Uno\nB - Dos\nC - Tres"}]) == []


class Test1001Tracklists:
    def test_reading_a_page(self):
        title, entries = parse_1001_page(tl_page(TL_ROWS))
        assert title == "Mind Against @ Zouk Tokyo, Japan 2026-12-10"
        assert [(e.artist, e.title) for e in entries] == [
            ("Mind Against & ID", "ID"), ("HotLap", "Crossing"), ("Luch", "Shepard's Tone"),
        ]
        assert entries[0].is_id
        assert entries[1].label == "GLOBAL UNDERGROUND"
        assert [e.start for e in entries] == [0, 245, 610]

    def test_all_zero_cues_mean_no_times(self):
        rows = [(a, n, 0, l) for a, n, _c, l in TL_ROWS]
        _title, entries = parse_1001_page(tl_page(rows))
        assert [e.start for e in entries] == [None, None, None]

    def test_a_human_check_is_reported_not_bypassed(self):
        page = '<script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script>'
        from services.tracklist_service import TracklistBlockedError
        with pytest.raises(TracklistBlockedError):
            parse_1001_page(page)

    def test_reading_search_results(self):
        page = ('<a href="/tracklist/2mjz/mind-against-zouk.html">Mind Against @ Zouk Tokyo</a>'
                '<a href="/tracklist/2mjz/mind-against-zouk.html">Mind Against @ Zouk Tokyo</a>'
                '<a href="/tracklist/q1w/genesi.html">GENESI @ <b>Zouk</b> Tokyo</a>')
        assert parse_1001_search(page) == [
            ("Mind Against @ Zouk Tokyo", "https://www.1001tracklists.com/tracklist/2mjz/mind-against-zouk.html"),
            ("GENESI @ Zouk Tokyo", "https://www.1001tracklists.com/tracklist/q1w/genesi.html"),
        ]

    def test_recognizing_its_links(self):
        assert is_1001_url("https://www.1001tracklists.com/tracklist/x/y.html")
        assert not is_1001_url("https://www.youtube.com/watch?v=x")

    def test_titles_are_compared_by_their_words(self):
        assert similarity("Mind Against | Boiler Room: Zouk Tokyo (Full DJ Set)",
                          "Mind Against @ Zouk Tokyo, Japan 2026-12-10") >= 0.6
        assert similarity("Bicep live", "Mind Against @ Zouk") == 0

    def test_search_terms_drop_the_noise(self):
        assert search_terms("Mind Against | Zouk Tokyo [4K] (Full Set) 2026") == "Mind Against Zouk Tokyo"


def _info(**fields):
    base = {"title": "Un set", "uploader": "Canal", "duration": 3600,
            "webpage_url": "https://www.youtube.com/watch?v=abc", "extractor_key": "Youtube"}
    return base | fields


class FakeNet:
    def __init__(self, info=None, comments=None, pages=None):
        self.info_value = info or _info()
        self.comments = comments or []
        self.pages = pages or {}
        self.calls = []

    def info(self, url, comments=False):
        self.calls.append(("info", comments))
        return {"comments": self.comments} if comments else self.info_value

    def get(self, url, data=None):
        self.calls.append(("get", url))
        page = self.pages.get(url.split("?")[0])
        if isinstance(page, Exception):
            raise page
        if page is None:
            raise OSError("sin red")
        return page


class TestTheService:
    def test_chapters_come_first(self):
        net = FakeNet(_info(chapters=[{"title": f"A{i} - T{i}", "start_time": i * 60} for i in range(4)],
                            description=DESCRIPTION))
        result = TracklistService(net.info, net.get).analyze("https://youtu.be/abc")
        assert result.source == FROM_CHAPTERS and len(result.entries) == 4
        assert result.title == "Un set" and result.listenable

    def test_then_the_description(self):
        net = FakeNet(_info(description=DESCRIPTION))
        result = TracklistService(net.info, net.get).analyze("https://youtu.be/abc")
        assert result.source == FROM_DESCRIPTION and len(result.entries) == 3
        assert ("info", True) not in net.calls  # no hizo falta leer comentarios

    def test_then_the_comments(self):
        comment = "\n".join(f"{i}:00 Artista {i} - Tema {i}" for i in range(1, 8))
        net = FakeNet(_info(description="Gracias por venir!"), comments=[{"text": comment}])
        result = TracklistService(net.info, net.get).analyze("https://youtu.be/abc")
        assert result.source == FROM_COMMENTS and len(result.entries) == 7

    def test_soundcloud_has_no_comments_to_read(self):
        net = FakeNet(_info(description="", extractor_key="Soundcloud"))
        TracklistService(net.info, net.get).analyze("https://soundcloud.com/a/b")
        assert ("info", True) not in net.calls

    def test_then_a_matching_set_on_1001tracklists_loads_by_itself(self):
        tl_url = "https://www.1001tracklists.com/tracklist/2mjz/mind-against-zouk.html"
        net = FakeNet(
            _info(title="Mind Against | Zouk Tokyo (Full DJ Set)", description=""),
            pages={
                "https://www.1001tracklists.com/search/result.php":
                    f'<a href="/tracklist/2mjz/mind-against-zouk.html">Mind Against @ Zouk Tokyo, Japan</a>',
                tl_url: tl_page(TL_ROWS),
            })
        result = TracklistService(net.info, net.get).analyze("https://youtu.be/abc")
        assert result.source == FROM_SEARCH and len(result.entries) == 3
        assert "Mind Against @ Zouk Tokyo" in result.note

    def test_loose_matches_are_offered_not_loaded(self):
        net = FakeNet(
            _info(title="Mind Against | Zouk Tokyo", description=""),
            pages={"https://www.1001tracklists.com/search/result.php":
                   '<a href="/tracklist/q1w/genesi.html">GENESI @ Warehouse Project</a>'})
        result = TracklistService(net.info, net.get).analyze("https://youtu.be/abc")
        assert not result.found
        assert result.candidates == [("GENESI @ Warehouse Project",
                                      "https://www.1001tracklists.com/tracklist/q1w/genesi.html")]
        assert "escuchando" in result.note

    def test_nothing_anywhere_suggests_listening(self):
        net = FakeNet(_info(description=""))
        result = TracklistService(net.info, net.get).analyze("https://youtu.be/abc")
        assert not result.found and result.listenable
        assert "escuchando el audio" in result.note

    def test_a_1001tracklists_link_is_read_directly(self):
        url = "https://www.1001tracklists.com/tracklist/2mjz/mind-against-zouk.html"
        net = FakeNet(pages={url: tl_page(TL_ROWS)})
        result = TracklistService(net.info, net.get).analyze(url)
        assert result.source == FROM_1001 and result.title.startswith("Mind Against")
        assert ("info", False) not in net.calls
        assert not result.listenable

    def test_a_blocked_1001tracklists_page_explains_what_to_do(self):
        url = "https://www.1001tracklists.com/tracklist/2mjz/x.html"
        net = FakeNet(pages={url: '<script src="https://challenges.cloudflare.com/x.js">'})
        result = TracklistService(net.info, net.get).analyze(url)
        assert not result.found and "Pegar tracklist" in result.note

    def test_results_are_remembered_during_the_session(self):
        net = FakeNet(_info(description=DESCRIPTION))
        service = TracklistService(net.info, net.get)
        service.analyze("https://youtu.be/abc")
        service.analyze(" https://youtu.be/abc ")
        assert net.calls.count(("info", False)) == 1

    def test_pasted_text(self):
        result = TracklistService(FakeNet().info, FakeNet().get).from_text("A - Uno\nB - Dos")
        assert result.source == FROM_PASTED and len(result.entries) == 2

    def test_pasted_text_without_tracks_says_how(self):
        result = TracklistService(FakeNet().info, FakeNet().get).from_text("hola")
        assert not result.found and "Artista - Tema" in result.note

    def test_copying_as_text(self):
        tracklist = Tracklist("u", entries=[TracklistEntry(1, "Bicep", "Glue", 0),
                                            TracklistEntry(2, "Kerri Chandler", "Rain", 3750, "MADHOUSE")])
        assert tracklist.as_text() == "01. [0:00] Bicep - Glue\n02. [1:02:30] Kerri Chandler - Rain [MADHOUSE]"

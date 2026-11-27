import pytest

from madridsim import config
from madridsim.gtfs.network import _bands_from_departures, _load_gtfs, load_network, scheduled_headway


def test_departures_become_bands_and_the_changeover_gap_is_folded_in():
    # Six 10-minute gaps, one 5-minute changeover, three 15-minute gaps.
    times = [21600, 22200, 22800, 23400, 24000, 24600, 25200, 25500, 26400, 27300, 28200]
    # The last band runs one headway past the last departure, as a frequencies.txt band would.
    assert _bands_from_departures(times) == [(21600, 25500, 600), (25500, 29100, 900)]


def test_a_stray_gap_inside_one_spacing_does_not_split_the_band():
    assert _bands_from_departures([0, 600, 1200, 1500, 2100, 2700]) == [(0, 3300, 600)]


def test_too_few_departures_make_no_bands():
    assert _bands_from_departures([]) == []
    assert _bands_from_departures([21600]) == []
    assert _bands_from_departures([21600, 21600]) == []


def _write(path, *lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture
def feed(tmp_path):
    _write(tmp_path / "routes.txt",
           "route_id,route_short_name,route_long_name,route_color,route_text_color",
           "R5,5,Five,FFFFFF,000000", "R9,ML9,Tram nine,FFFFFF,000000", "R3,3,Three,FFFFFF,000000")
    _write(tmp_path / "calendar.txt",
           "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date",
           "WD,1,1,1,1,0,0,0,20260101,20261231", "SA,0,0,0,0,0,1,0,20260101,20261231")
    _write(tmp_path / "trips.txt",
           "route_id,service_id,trip_id,direction_id",
           "R5,WD,F1,0",
           "R9,WD,A1,0", "R9,WD,A2,0", "R9,WD,A3,0", "R9,WD,A4,0",  # from the terminus A
           "R9,WD,B1,1", "R9,WD,B2,1",  # the other direction
           "R9,WD,M1,0",  # a short-turn trip that starts mid-line
           "R9,GONE,X1,0",  # a service the calendar doesn't know
           "R9,SA,S1,0", "R9,SA,S2,0")
    # Rows are out of order on purpose: a trip's first stop is the lowest stop_sequence, not the first row.
    _write(tmp_path / "stop_times.txt",
           "trip_id,stop_sequence,stop_id,arrival_time,departure_time",
           "F1,1,P,06:00:00,06:00:00",
           "A1,2,C,06:09:00,06:09:00", "A1,1,A,06:00:00,06:00:00",
           "A2,1,A,06:10:00,06:10:00", "A3,1,A,06:20:00,06:20:00", "A4,1,A,06:30:00,06:30:00",
           "B1,1,B,06:05:00,06:05:00", "B2,1,B,06:15:00,06:15:00",
           "M1,1,M,06:07:00,06:07:00",
           "X1,1,A,06:00:00,06:00:00",
           "S1,1,A,08:00:00,08:00:00", "S2,1,A,08:30:00,08:30:00")
    _write(tmp_path / "frequencies.txt",
           "trip_id,start_time,end_time,headway_secs", "F1,06:00:00,22:00:00,300")
    return tmp_path


def test_headways_come_from_trip_times_where_the_feed_has_no_frequencies(feed):
    headways = {}
    _load_gtfs(feed, {}, headways)
    # Terminus A has the most trips, so it stands for the line; the short turn and the other direction don't count.
    assert headways["ML9"] == {"weekday": [(21600, 24000, 600)], "saturday": [(28800, 32400, 1800)]}


def test_published_frequencies_are_kept_and_a_line_without_trips_stays_unscheduled(feed):
    headways = {}
    _load_gtfs(feed, {}, headways)
    assert headways["5"] == {"weekday": [(21600, 79200, 300)]}
    assert "3" not in headways


@pytest.mark.skipif(not (config.GTFS_DIR / "metro_ligero" / "stop_times.txt").exists(), reason="needs downloaded GTFS")
def test_ml1_has_a_timetable_on_every_day_type():
    net = load_network()
    for day in ("weekday", "friday", "saturday", "sunday"):
        assert 120 <= scheduled_headway(net, "ML1", day, 12 * 3600) <= 1800

from datetime import datetime

from madridsim.gtfs.emt_schedule import bus_line_info, bus_scheduled_headway

THU_0730 = datetime(2026, 10, 22, 7, 30).timestamp()
THU_0800 = datetime(2026, 10, 22, 8, 0).timestamp()
SAT_0800 = datetime(2026, 10, 24, 8, 0).timestamp()


def test_line_is_matched_by_short_name_not_route_id(emt_feed):
    assert bus_scheduled_headway("1", "CRISTO REY", THU_0730) == 960
    assert bus_scheduled_headway("001", "MONCLOA", THU_0730) == 480


def test_destination_ignores_case_and_accents(emt_feed):
    assert bus_scheduled_headway("27", "plaza castilla", THU_0800) == 360
    assert bus_scheduled_headway("27", "ARGUELLES", THU_0800) == 420


def test_trips_repeating_one_band_do_not_divide_the_headway(emt_feed):
    assert bus_scheduled_headway("27", "PLAZA CASTILLA", THU_0800) == 360  # three trips, still 360


def test_service_follows_the_day_and_calendar_exceptions(emt_feed):
    assert bus_scheduled_headway("27", "PLAZA CASTILLA", SAT_0800) == 720
    assert bus_scheduled_headway("27", "ARGUELLES", datetime(2026, 11, 7, 9, 30).timestamp()) == 600


def test_after_midnight_belongs_to_the_previous_service_day(emt_feed):
    assert bus_scheduled_headway("27", "PLAZA CASTILLA", datetime(2026, 10, 23, 0, 30).timestamp()) == 1800


def test_band_edges_and_misses_give_none(emt_feed):
    assert bus_scheduled_headway("27", "PLAZA CASTILLA", datetime(2026, 10, 22, 7, 59, 59).timestamp()) == 360
    assert bus_scheduled_headway("27", "PLAZA CASTILLA", datetime(2026, 10, 22, 12, 0, 0).timestamp()) is None
    assert bus_scheduled_headway("N1", "PLAZA CASTILLA", THU_0800) is None
    assert bus_scheduled_headway("27", "NOWHERE", THU_0800) is None
    assert bus_scheduled_headway("27", "PLAZA CASTILLA", datetime(2025, 10, 22, 8, 0).timestamp()) is None  # before the calendar starts


def test_destination_spelled_differently_by_the_api_still_finds_its_direction(emt_feed):
    # The API says "ESTACION DE ATOCHA" and "BARRIO PEÑAGRANDE"; the feed says "Estacion Atocha" and "Bo Penagrande".
    assert bus_scheduled_headway("001", "ESTACION DE ATOCHA", THU_0730) == 540
    assert bus_scheduled_headway("67", "BARRIO PEÑAGRANDE", THU_0730) == 480


def test_a_destination_sharing_only_generic_words_is_not_matched(emt_feed):
    assert bus_scheduled_headway("27", "PLAZA ELIPTICA", THU_0800) is None  # "PLAZA" alone does not make it Plaza Castilla


def test_a_destination_that_fits_two_directions_equally_is_not_matched(emt_feed):
    assert bus_scheduled_headway("27", "CASTILLA", THU_0800) is None  # "Plaza Castilla" and "Castilla Norte" tie
    assert bus_scheduled_headway("27", "CASTILLA NORTE", THU_0800) == 600  # an exact name still wins


def test_bus_line_info(emt_feed):
    assert bus_line_info()["001"] == {"long_name": "Estacion de Atocha - Moncloa", "color": "#0178BC", "text_color": "#FFFFFF"}
    assert bus_line_info()["1"]["long_name"] == "Plaza de Cristo Rey - Prosperidad"

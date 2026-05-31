from coros import pace as P


def test_pace_to_ms():
    assert P.pace_to_sec_per_km("5:50") == 350
    assert P.pace_to_ms_per_km("5:00") == 300000


def test_pace_range_orders_fast_first():
    assert P.parse_pace_range("5:00-5:10") == (300000, 310000)
    assert P.parse_pace_range("5:10-5:00") == (300000, 310000)  # reordered
    assert P.parse_pace_range("6:00") == (360000, 360000)


def test_distance_parsing():
    assert P.parse_distance_m("8km") == 8000
    assert P.parse_distance_m("500m") == 500
    assert round(P.parse_distance_m("5mi")) == 8047
    assert P.parse_distance_m(10) == 10000  # bare number = km


def test_duration_parsing():
    assert P.parse_duration_s("45min") == 2700
    assert P.parse_duration_s("90s") == 90
    assert P.parse_duration_s("1h") == 3600
    assert P.parse_duration_s(10) == 600  # bare number = minutes


def test_coros_distance_units():
    assert P.metres_to_coros_distance(3026.44) == 302644  # matches captured template


def test_pace_target_fields():
    t = P.parse_pace_target("5:00-5:10")
    assert t["intensityType"] == 3
    assert t["intensityValue"] == 300000
    assert t["intensityValueExtend"] == 310000
    assert t["isIntensityPercent"] is False


def test_hr_bpm_target():
    t = P.parse_hr_target("145-152")
    assert t["intensityType"] == 2
    assert t["isIntensityPercent"] is False
    assert (t["intensityValue"], t["intensityValueExtend"]) == (145, 152)


def test_hr_zone_target():
    t = P.parse_hr_target("Z2")
    assert t["intensityType"] == 2
    assert t["isIntensityPercent"] is True
    assert t["intensityPercent"] == 72000
    assert t["intensityPercentExtend"] == 82000

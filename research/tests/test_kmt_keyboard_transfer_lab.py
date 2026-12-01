from research.kmt.keyboard_transfer_lab import mouse_domain_stats, paired_key_timing


def test_pairing_uses_key_identity_ephemerally_and_drops_incomplete_events():
    events = [
        {"Epoch": 1.000, "Key": "KeyA", "Event": "Pressed"},
        {"Epoch": 1.010, "Key": "KeyB", "Event": "Pressed"},
        {"Epoch": 1.020, "Key": "KeyA", "Event": "Pressed"},
        {"Epoch": 1.060, "Key": "KeyA", "Event": "Released"},
        {"Epoch": 1.090, "Key": "KeyB", "Event": "Released"},
        {"Epoch": 1.100, "Key": "KeyC", "Event": "Pressed"},
    ]
    paired = paired_key_timing(events)
    assert len(paired) == 2
    assert set(paired[0]) == {"start_ms", "end_ms"}
    assert round(paired[0]["end_ms"]) == 60
    assert round(paired[1]["start_ms"]) == 10


def test_pixel_kinematics_uses_time_and_flags_missing_data():
    assert not mouse_domain_stats([])[3].any()
    series = [{"Epoch": i * .02, "Coordinates": [10 + i, 20]} for i in range(5)]
    count, speeds, derived, present = mouse_domain_stats(series)
    assert count == 5 and present.all()
    assert len(speeds) == 4
    assert abs(derived[1] - 50) < 1e-8
    assert abs(derived[5]) < 1e-8

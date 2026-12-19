from tests.conftest import fx
from wifi_doctor.collectors.system_profiler import Channel, Neighbour, parse_system_profiler
from wifi_doctor.diagnostics.channels import analyze_scan, merge_neighbours, name_band_mismatch, overlaps


def test_24ghz_overlap():
    assert overlaps(Channel(1, "2.4"), Channel(3, "2.4"))
    assert not overlaps(Channel(1, "2.4"), Channel(6, "2.4"))
    assert not overlaps(Channel(6, "2.4"), Channel(11, "2.4"))
    assert overlaps(Channel(6, "2.4", 40), Channel(9, "2.4"))


def test_5ghz_bonded_blocks():
    assert overlaps(Channel(36, "5", 80), Channel(44, "5", 20))
    assert overlaps(Channel(40, "5", 80), Channel(48, "5", 40))
    assert not overlaps(Channel(36, "5", 80), Channel(52, "5", 80))
    assert not overlaps(Channel(36, "5", 80), Channel(149, "5", 80))
    assert not overlaps(Channel(36, "5", 80), Channel(1, "2.4"))


def test_name_band_mismatch():
    assert name_band_mismatch(Neighbour("HOME-2.4G-x", Channel(36, "5", 80)))
    assert name_band_mismatch(Neighbour("HOME-5G-x", Channel(6, "2.4")))
    assert not name_band_mismatch(Neighbour("HOME-5G-x", Channel(36, "5")))
    assert not name_band_mismatch(Neighbour("Cafe", Channel(36, "5")))


def test_merge_deduplicates_and_prefers_rssi():
    a = [Neighbour("X", Channel(1, "2.4"))]
    b = [Neighbour("X", Channel(1, "2.4"), rssi_dbm=-70), Neighbour("Y", Channel(6, "2.4"))]
    m = merge_neighbours([a, b])
    assert len(m) == 2 and next(n for n in m if n.ssid == "X").rssi_dbm == -70


def test_analyze_real_scan():
    s = parse_system_profiler(fx("system_profiler.json"), "en0")
    a = analyze_scan(s.ssid, s.channel, s.neighbours, s.supported_channels)
    assert sum(1 for n in a.networks if n["self"]) == 1
    assert a.suspect == 2  # two "2.4G" names reported on channel 36
    # only the genuine 5 GHz neighbour on 36 overlaps; suspects excluded
    assert [n["channel"] for n in a.cochannel] == [36] and len(a.cochannel) == 1
    assert set(a.blocks_5g_80) == {36, 52, 149}
    assert a.blocks_5g_80[52]["dfs"] and a.blocks_5g_80[52]["networks"] == 0
    assert a.blocks_5g_80[149]["networks"] == 2
    assert a.channels_24[11] >= 3

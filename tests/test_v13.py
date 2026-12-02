"""v0.13: cross-label duplicate merge (#28) and flight numbers from context/text (#27)."""

from airframes_mcp.tools.messages import dedupe, fill_flight_numbers

H1 = ("- #T1011333AKLDUNZ.MEDLINK\n\tMEDLINK CASE OPENED\n\tCASE NO IFN0036176\n\t\n\tYOUR MEDLINK CASE "
      "NUMBER IS IFN0036176 MEDICATION NAME: METOCLOPRAMIDE - #T1STRENGTH/SIZE: 10MG/2ML FORM: INJECTION "
      "KIT LOCATION: PHYSICIAN'S KIT GIVE __1_ PILLS BY MOUTH TO BE SWALLOWED\n\t\n\t")
RA = ("QUAKLDUNZ~1011333\n\tINFLIGHT MEDICAL\n\tMEDLINK CASE OPENED\n\tCASE NO IFN0036176\n\t\n\tYOUR "
      "MEDLINK CASE NUMBER IS IFN0036176 MEDICATION NAME: METOCLOPRAMIDE STRENGTH/SIZE: 10MG/2ML FORM: "
      "INJECTION KIT LOCATION: PHYSICIAN'S KIT GIVE __1_ PILLS BY MOUTH TO BE SWALLOWED\n\t\n\t")


def _m(label, text, ts, tail="ZK-OKM", station="MD-YMML-SATCOM", **kw):
    return {"label": label, "text": text, "timestamp": ts, "tail": tail, "station": {"ident": station}, **kw}


def test_same_content_on_two_labels_merges():
    out = dedupe([_m("H1", H1, "2026-12-01T13:34:23Z"), _m("RA", RA, "2026-12-01T13:34:10Z", station="X")])
    assert len(out) == 1
    assert out[0]["labels"] == ["H1", "RA"] and out[0]["heardBy"] == ["MD-YMML-SATCOM", "X"]


def test_cross_label_merge_needs_same_aircraft_and_time():
    other = dedupe([_m("H1", H1, "2026-12-01T13:34:23Z"), _m("RA", RA, "2026-12-01T13:34:10Z", tail="ZK-OKN")])
    late = dedupe([_m("H1", H1, "2026-12-01T13:34:23Z"), _m("RA", RA, "2026-12-01T13:30:00Z")])
    assert len(other) == 2 and len(late) == 2


def test_short_texts_never_merge_across_labels():
    a = _m("H1", "HDR\nOK THANKS", "2026-12-01T13:34:23Z")
    b = _m("RA", "OTHER\nOK THANKS", "2026-12-01T13:34:20Z")
    assert len(dedupe([a, b])) == 2


def test_same_label_copies_still_merge_as_before():
    out = dedupe([_m("H1", H1, "2026-12-01T13:34:23Z"), _m("H1", H1, "2026-12-01T13:34:40Z", station="Y")])
    assert len(out) == 1 and "labels" not in out[0] and out[0]["heardBy"] == ["MD-YMML-SATCOM", "Y"]


def test_flight_number_from_same_flight():
    msgs = [{"flightId": 7, "flightNumber": "NZ283", "text": "x"}, {"flightId": 7, "text": "MEDLINK"},
            {"flightId": 8, "text": "nothing"}]
    fill_flight_numbers(msgs)
    assert msgs[1]["flightNumber"] == "NZ283" and msgs[1]["flightNumberFrom"] == "same flight"
    assert "flightNumber" not in msgs[2]


def test_flight_number_from_text():
    agm = {"text": ".TULYVAA 021348\n\tAGM\n\tAN N843AN/FI AA0103\n\t-   ARE"}
    dg = {"text": "UA1158/01 KLAX PHNL\nDG SUMMARY"}
    junk = {"text": "/PPTCDYA.ADS.N2996808061321662102140A502E43"}
    fill_flight_numbers([agm, dg, junk])
    assert (agm["flightNumber"], agm["flightNumberFrom"]) == ("AA0103", "text")
    assert dg["flightNumber"] in ("UA1158",)
    assert "flightNumber" not in junk

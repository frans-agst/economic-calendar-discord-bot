"""Tests for parsing and filtering logic."""

from __future__ import annotations

from datetime import UTC, datetime

from parser import (
    Event,
    filter_events,
    parse_forexfactory_html,
    parse_forexfactory_json,
    parse_generic_json,
)


def _sample_ff_payload():
    return [
        {
            "title": "Non-Farm Employment Change",
            "country": "USD",
            "date": "2026-07-03T08:30:00-04:00",
            "impact": "High",
            "forecast": "180K",
            "previous": "175K",
        },
        {
            "title": "ECB Press Conference",
            "country": "EUR",
            "date": "2026-07-03T08:45:00-04:00",
            "impact": "High",
        },
        {
            "title": "Some Minor Index",
            "country": "USD",
            "date": "2026-07-03T10:00:00-04:00",
            "impact": "Low",
        },
        {
            "title": "AUD Cash Rate",
            "country": "AUD",
            "date": "2026-07-03T00:30:00-04:00",
            "impact": "High",
        },
    ]


def test_parse_forexfactory_json_basic():
    events = parse_forexfactory_json(_sample_ff_payload())
    assert len(events) == 4
    nfp = events[0]
    assert nfp.title == "Non-Farm Employment Change"
    assert nfp.currency == "USD"
    assert nfp.impact == "high"
    assert nfp.forecast == "180K"
    # Stored as UTC.
    assert nfp.when.tzinfo == UTC
    assert nfp.when.hour == 12  # 08:30 EDT -> 12:30 UTC
    assert nfp.when.minute == 30


def test_filter_events_currency_and_impact():
    events = parse_forexfactory_json(_sample_ff_payload())
    filtered = filter_events(
        events, currencies=["USD", "EUR", "GBP"], high_impact_only=True
    )
    titles = [e.title for e in filtered]
    # Low-impact USD and high-impact AUD are both excluded.
    assert "Non-Farm Employment Change" in titles
    assert "ECB Press Conference" in titles
    assert "Some Minor Index" not in titles
    assert "AUD Cash Rate" not in titles
    # Sorted chronologically.
    assert filtered == sorted(filtered, key=lambda e: e.when)


def test_filter_deduplicates_by_uid():
    payload = _sample_ff_payload()
    # Duplicate the NFP entry (e.g. present in both this-week and next-week feeds).
    payload.append(dict(payload[0]))
    events = parse_forexfactory_json(payload)
    filtered = filter_events(events, currencies=["USD"], high_impact_only=True)
    assert sum(1 for e in filtered if e.title.startswith("Non-Farm")) == 1


def test_parse_generic_json_alternate_keys():
    payload = {
        "events": [
            {
                "event": "Retail Sales m/m",
                "currency": "GBP",
                "datetime": "2026-07-04T07:00:00+00:00",
                "importance": "high",
                "estimate": "0.3%",
            }
        ]
    }
    events = parse_generic_json(payload, source="test")
    assert len(events) == 1
    assert events[0].currency == "GBP"
    assert events[0].impact == "high"
    assert events[0].forecast == "0.3%"
    assert events[0].source == "test"


def test_parse_generic_json_epoch_millis():
    payload = [
        {
            "name": "CPI y/y",
            "country": "USD",
            "timestamp": 1_780_000_000_000,  # milliseconds
            "impact": "3",
        }
    ]
    events = parse_generic_json(payload)
    assert len(events) == 1
    assert events[0].impact == "high"
    assert events[0].when.year >= 2026


def test_parse_forexfactory_html_reads_nested_impact_icon():
    html = """
    <script>
      window.FF = { timezone_name: 'Asia/Singapore' };
    </script>
    <table>
      <tr class="calendar__row">
        <td class="calendar__date">Mon Jul 20</td>
        <td class="calendar__time">8:30am</td>
        <td class="calendar__currency">USD</td>
        <td class="calendar__impact">
          <span class="icon icon--ff-impact-red"></span>
        </td>
        <td class="calendar__event">High Impact Event</td>
      </tr>
      <tr class="calendar__row">
        <td class="calendar__time">9:00am</td>
        <td class="calendar__currency">USD</td>
        <td class="calendar__impact">
          <span class="icon icon--ff-impact-yel"></span>
        </td>
        <td class="calendar__event">Low Impact Event</td>
      </tr>
    </table>
    """

    events = parse_forexfactory_html(html, datetime(2026, 7, 20, tzinfo=UTC))

    assert [event.impact for event in events] == ["high", "low"]
    assert events[0].when == datetime(2026, 7, 20, 0, 30, tzinfo=UTC)
    filtered = filter_events(events, currencies=["USD"], high_impact_only=True)
    assert [event.title for event in filtered] == ["High Impact Event"]


def test_event_uid_stable_across_time_shift():
    base = Event(
        title="CPI m/m",
        currency="USD",
        impact="high",
        when=datetime(2026, 7, 3, 12, 30, tzinfo=UTC),
    )
    shifted = Event(
        title="CPI m/m",
        currency="USD",
        impact="high",
        when=datetime(2026, 7, 3, 12, 45, tzinfo=UTC),
    )
    # Same day + currency + title -> same uid despite a 15-minute correction.
    assert base.uid == shifted.uid


def test_when_in_timezone_conversion():
    from zoneinfo import ZoneInfo

    event = Event(
        title="x",
        currency="USD",
        impact="high",
        when=datetime(2026, 7, 3, 12, 30, tzinfo=UTC),
    )
    wib = event.when_in(ZoneInfo("Asia/Jakarta"))
    assert wib.hour == 19  # UTC+7
    assert wib.minute == 30

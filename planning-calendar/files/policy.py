"""Check one service's independently approved publication boundary before any call."""
from calendar_publisher.models import parse_config

KINDS = {
    "planning": {"project_timeline", "task", "event_appointment", "maintenance_visit", "expected_delivery"},
    "management": {"task", "todo_assignment", "receivable", "payable"},
}


def validate_feed(feed, mode, raw, binding):
    if mode not in {"preview", "run"} or feed not in KINDS or binding["feed"] != feed:
        raise ValueError("invalid feed or mode")
    cfg = parse_config(raw)
    destination = cfg.mappings[0].destination
    if (cfg.company_key != binding["company_key"]
            or cfg.site_fqdn != binding["site_fqdn"]
            or cfg.accounting_company != binding["accounting_company"]
            or cfg.expected_source_user != binding["reader"]
            or cfg.expected_google_account != binding["writer"]
            or destination.calendar_id != binding["calendar_id"]
            or destination.audience != feed
            or destination.ownership_mode.value != "adopted"
            or destination.expected_data_owner != binding["owner"]
            or destination.expected_reader_groups != (binding["group"],)
            or destination.expected_writer_accounts != (binding["writer"],)
            or set(destination.allowed_owner_accounts) - {binding["owner"], binding["calendar_id"]}):
        raise ValueError("identity or audience mismatch")

    sources = {}
    for mapping in cfg.mappings:
        if (mapping.kind.value not in KINDS[feed]
                or mapping.enabled is not (mode == "run")
                or mapping.destination != destination
                or mapping.source in sources):
            raise ValueError("unexpected mapping")
        sources[mapping.source] = [mapping.mapping_id, mapping.kind.value, mapping.label.value]
    if sources != binding["sources"]:
        raise ValueError("source grant mismatch")

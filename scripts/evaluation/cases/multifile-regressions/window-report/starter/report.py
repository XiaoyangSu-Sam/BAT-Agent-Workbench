from instants import in_window


def totals_by_account(events, start, end):
    totals = {}
    for event in events:
        if in_window(event["at"], start, end):
            totals[event["account"]] = event["amount"]
    return totals

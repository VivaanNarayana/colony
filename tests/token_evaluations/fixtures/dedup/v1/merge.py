from keys import group


def merge(records):
    latest = {}
    for record in records:
        latest[group(record)] = record["id"]
    return list(latest.values())

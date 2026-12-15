from buckets import bucket

NODES = ("north", "east", "west")


def destination(key):
    return NODES[bucket(key, len(NODES))]

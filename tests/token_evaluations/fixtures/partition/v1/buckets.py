def bucket(key, count):
    return sum(key.encode("utf-8")) % count

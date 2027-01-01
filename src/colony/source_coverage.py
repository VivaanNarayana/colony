"""Line references for task-local source already delivered to a worker."""


def intersections(start, end, ranges):
    """Canonical, disjoint intersections of inclusive source line ranges."""
    hits = []
    for a, b in sorted(ranges):
        a, b = max(start, a), min(end, b)
        if a > b:
            continue
        if hits and a <= hits[-1][1] + 1:
            hits[-1][1] = max(b, hits[-1][1])
        else:
            hits.append([a, b])
    return hits


def render(content, start, reused):
    """Preserve every new line verbatim and mark gaps so they cannot be joined as code."""
    lines = content.split("\n")
    result = []
    cursor = start
    for a, b in reused:
        result.extend(lines[cursor - start:a - start])
        result.append(f"[use earlier lines {a}-{b}]")
        cursor = b + 1
    result.extend(lines[cursor - start:])
    return "\n".join(result)


def gaps(pages):
    """Suggest only genuinely unseen lines of each prepared file."""
    files = {}
    for page in pages:
        key = (page["path"], page["file_lines"])
        files.setdefault(key, []).append((page["start_line"], page["end_line"]))
    missing = {}
    for (path, count), ranges in files.items():
        cursor = 1
        for a, b in intersections(1, count, ranges) + [[count + 1, count + 1]]:
            if cursor < a:
                missing.setdefault(path, []).append([cursor, a - 1])
            cursor = b + 1
    return missing


def compact(page, ranges, visible_end):
    """Project only the transport copy. Original evidence and pagination stay intact."""
    if not ranges or page.get("start_offset") or not page.get("content") or "[REDACTED]" in page["content"]:
        return page
    start = page["start_line"]
    reused = intersections(start, visible_end, ranges)
    if not reused:
        return page
    return dict(page, content=render(page["content"], start, reused), reused_lines=reused, complete_file=False)

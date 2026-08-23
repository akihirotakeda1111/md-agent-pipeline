def normalize_csv(value: str) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []

    for item in value.split(","):
        normalized = item.strip().lower()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        result.append(normalized)

    return tuple(result)

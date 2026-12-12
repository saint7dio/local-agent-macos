def clean_names(names):
    """Trim names and remove empty or duplicate entries in input order."""
    result = []
    seen = set()
    for name in names:
        name = name.strip()
        key = name.casefold()
        if name and key not in seen:
            result.append(name)
            seen.add(key)
    return result

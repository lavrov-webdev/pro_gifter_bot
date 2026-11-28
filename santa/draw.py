def candidates(players: set[int], choices: dict[int, int], giver: int) -> set[int]:
    """Return heads of other paths, or the head of the final spanning path."""
    if giver not in players or giver in choices or len(players) < 2:
        return set()
    previous = {receiver: sender for sender, receiver in choices.items()}
    head = giver
    while head in previous:
        head = previous[head]
    heads = players - previous.keys()
    return heads - {head} if len(heads) > 1 else {head}

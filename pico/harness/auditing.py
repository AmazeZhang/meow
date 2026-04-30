import json

def approve(policy, read_only, name, args):
    if read_only:
        return False
    if policy == "auto":
        return True
    if policy == "never":
        return False
    try:
        answer = input(f"approve {name} {json.dumps(args, ensure_ascii=True)}? [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}

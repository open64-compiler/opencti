"""Status objects sent to the dashboard by execution providers."""


def check(state, code, message):
    return {"state": state, "code": code, "message": message}

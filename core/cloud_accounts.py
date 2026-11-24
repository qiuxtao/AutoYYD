from string import whitespace


ACCOUNT_WHITESPACE = whitespace + "\u3000"
CLOUD_ACCOUNT_DUPLICATE = "cloud_account_already_bound"


def cloud_account_key(school_id: str | None, username: str | None) -> tuple[str, str]:
    return (school_id or "").strip(ACCOUNT_WHITESPACE), (username or "").strip(ACCOUNT_WHITESPACE)

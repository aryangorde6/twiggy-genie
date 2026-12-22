"""Commerce operations take a Session and an authenticated user id.

Use one transaction per call (e.g. with SessionLocal.begin() as session).
The caller commits the operation or rolls it back on an exception.
"""

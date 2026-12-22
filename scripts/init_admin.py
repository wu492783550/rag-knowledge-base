"""Initialize a local administrator using interactive credentials, never CLI secrets."""
import getpass

from sqlalchemy import select

from rag_api.db import session_scope
from rag_api.models import User, Workspace
from rag_api.security import hash_password


def main():
    username = input('Administrator username: ').strip()
    password = getpass.getpass('Password (12+ characters): ')
    if not username or len(password) < 12:
        raise SystemExit('Username and a password of at least 12 characters are required.')
    with session_scope() as db:
        if db.scalar(select(User).where(User.username == username)):
            raise SystemExit('User already exists; no credentials changed.')
        workspace = db.scalar(select(Workspace).order_by(Workspace.id).limit(1))
        if workspace is None:
            workspace = Workspace(name='Knowledge workspace')
            db.add(workspace)
            db.flush()
        db.add(User(workspace_id=workspace.id, username=username,
                    password_hash=hash_password(password), role='admin'))
    print('Administrator initialized. Content access still requires explicit ACL.')


if __name__ == '__main__':
    main()

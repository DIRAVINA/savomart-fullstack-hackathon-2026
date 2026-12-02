"""Demo identity: the frontend sends X-User-Id for the persona picked in the role switcher.
Authorisation (who may do what) is still enforced server-side per role. Swapping this for
real auth (OIDC/JWT) only means replacing current_user()."""

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from .db import get_db
from .models import User

BD_MANAGER, BD_EXEC, SURVEY_MANAGER, SURVEY_EXEC = "bd_manager", "bd_exec", "survey_manager", "survey_exec"


def current_user(x_user_id: int | None = Header(default=None), db: Session = Depends(get_db)) -> User:
    if x_user_id is None:
        raise HTTPException(401, "Pick a demo user (X-User-Id header missing)")
    u = db.get(User, x_user_id)
    if not u:
        raise HTTPException(401, "Unknown user")
    return u


def require(*roles):
    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, f"This action needs role: {', '.join(roles)}")
        return user

    return dep

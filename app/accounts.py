"""Users, passwords and tokens."""

from __future__ import annotations

import hashlib
import hmac
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock, policy
from .catalog import catalog, kilometres
from .config import settings
from .db import Cart, ChatState, Token, User
from .policy import Diner, Refused
from .schemas import Profile, ProfileIn

DEFAULT_CITY = "Bengaluru"  # where R001, the dataset README's own example, is
MAX_KM_FROM_CENTRE = 40


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${key.hex()}"


def check_password(password: str, stored: str) -> bool:
    salt, key = (bytes.fromhex(part) for part in stored.split("$"))
    return hmac.compare_digest(key, hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1))


# Compared against when the email is unknown, so both failures take the same time.
_NO_USER_HASH = hash_password(secrets.token_hex(8))


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(s: Session, user_id: str, label: str) -> str:
    """A long random token. We keep only its hash, so this is the one time anyone sees it."""
    token = "twg_" + secrets.token_urlsafe(32)
    expires = clock.now() + settings.token_days * 86400
    s.add(Token(token_hash=_hash_token(token), user_id=user_id, label=label, expires_at=expires))
    return token


def user_id_for(s: Session, token: str) -> str | None:
    row = s.get(Token, _hash_token(token))
    return row.user_id if row and row.expires_at > clock.now() else None


def revoke(s: Session, token: str) -> None:
    if row := s.get(Token, _hash_token(token)):
        s.delete(row)


def apply_profile(user: User, edit: ProfileIn) -> None:
    """Used by sign-up, by the profile page and by the eval route. Reads names generously."""
    given = edit.model_fields_set
    try:
        if edit.diet:
            user.diet = policy.read_diet(edit.diet)
        if edit.city:
            city = policy.read_city(edit.city)
            if city != user.city:
                user.city = city
                user.lat, user.lng = catalog().centres[city]
                user.address = f"Central {city}"
    except ValueError as e:
        raise Refused("BAD_PROFILE", str(e)) from e
    if "allergens" in given:
        user.allergens = policy.read_allergens(edit.allergens)
    if edit.address:
        user.address = edit.address.strip()
    if edit.name is not None:
        user.name = edit.name.strip()
    if "budget" in given:
        user.budget = edit.budget or None
    if edit.lat is not None and edit.lng is not None:
        distance = kilometres(edit.lat, edit.lng, *catalog().centres[user.city])
        if distance > MAX_KM_FROM_CENTRE:
            raise Refused(
                "BAD_PROFILE", f"That location is {distance:,.0f} km from {user.city}. Pick the right city first."
            )
        user.lat, user.lng = edit.lat, edit.lng


def create_user(s: Session, profile: ProfileIn, email: str | None = None, password: str | None = None) -> User:
    email = email.strip().lower() if email else None
    if email and s.scalar(select(User.id).where(User.email == email)):
        raise Refused("EMAIL_TAKEN", "There is already an account with that email. Log in instead.")
    lat, lng = catalog().centres[DEFAULT_CITY]
    user = User(
        id=new_id("usr"), email=email, password_hash=hash_password(password) if password else None, name="",
        diet="veg", allergens=[], city=DEFAULT_CITY, address=f"Central {DEFAULT_CITY}", lat=lat, lng=lng,
        budget=None, created_at=clock.now(),
    )  # fmt: skip
    apply_profile(user, profile)
    s.add(user)
    s.flush()
    s.add_all([Cart(user_id=user.id, version=0), ChatState(user_id=user.id, limits={})])
    return user


def log_in(s: Session, email: str, password: str) -> User:
    user = s.scalar(select(User).where(User.email == email.strip().lower()))
    if not check_password(password, user.password_hash if user else _NO_USER_HASH) or user is None:
        raise Refused("BAD_LOGIN", "That email and password don't match an account.")
    return user


def as_diner(user: User) -> Diner:
    return Diner(user.diet, tuple(user.allergens), user.city, user.lat, user.lng, user.budget)


def profile_of(user: User) -> Profile:
    return Profile(
        email=user.email, name=user.name, diet=user.diet, allergens=user.allergens,
        not_tracked=policy.untracked(as_diner(user)), city=user.city, address=user.address, budget=user.budget,
    )  # fmt: skip

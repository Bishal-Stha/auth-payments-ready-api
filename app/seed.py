"""Idempotent demo seed script for local exploration only.

Creates fake admin and user accounts plus sample local-business services.
Do NOT use these demo passwords outside local development.

Usage:
    python -m app.seed
"""

import os

from sqlalchemy import select

from app.auth import hash_password
from app.database import SessionLocal
from app.models import Service, User, UserRole

DEMO_SERVICES = [
    ("Home AC Tune-Up", "Annual inspection and filter cleaning for split AC units.", 4500),
    ("Deep Apartment Cleaning", "Three-hour full apartment cleaning by a two-person crew.", 7900),
    ("Emergency Plumbing Visit", "Same-day diagnostic visit for leaks or clogged drains.", 6000),
    ("Laptop Battery Replacement", "Labor fee for standard laptop battery swap.", 3500),
]


def seed() -> None:
    admin_email = os.getenv("SEED_ADMIN_EMAIL", "admin@example.com").strip().lower()
    admin_password = os.getenv("SEED_ADMIN_PASSWORD", "demo-admin-pass-123")
    user_email = os.getenv("SEED_USER_EMAIL", "demo@example.com").strip().lower()
    user_password = os.getenv("SEED_USER_PASSWORD", "demo-user-pass-123")

    with SessionLocal() as db:
        admin = db.scalar(select(User).where(User.email == admin_email))
        if admin is None:
            admin = User(
                email=admin_email,
                hashed_password=hash_password(admin_password),
                role=UserRole.admin,
                is_active=True,
            )
            db.add(admin)
            db.commit()
            db.refresh(admin)

        demo_user = db.scalar(select(User).where(User.email == user_email))
        if demo_user is None:
            demo_user = User(
                email=user_email,
                hashed_password=hash_password(user_password),
                role=UserRole.user,
                is_active=True,
            )
            db.add(demo_user)
            db.commit()
            db.refresh(demo_user)

        existing_names = set(
            db.scalars(select(Service.name).where(Service.owner_id == demo_user.id)).all()
        )
        added = 0
        for name, description, price_cents in DEMO_SERVICES:
            if name not in existing_names:
                db.add(
                    Service(
                        name=name,
                        description=description,
                        price_cents=price_cents,
                        owner_id=demo_user.id,
                    )
                )
                added += 1
        db.commit()

    print(
        f"Seeded demo data (admin={admin_email}, user={user_email}, "
        f"new_services={added}). Fake local accounts only."
    )


if __name__ == "__main__":
    seed()

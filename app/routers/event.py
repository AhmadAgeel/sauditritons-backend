from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.exc import IntegrityError

from app import models, schemas, oauth2
from app.database import get_db
from app.rate_limits import guest_rsvp_ip_rate_limit
from app.turnstile import verify_turnstile
from app.ticket_codes import generate_ticket_code

from datetime import datetime, timezone


router = APIRouter(
    prefix="/events",
    tags=["Events"],
)


def aware_utc(value: datetime) -> datetime:
    """Treat timezone-less values from lightweight test databases as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def validate_registration(event: models.Event, db: Session, requested_seats: int = 1):
    now = datetime.now(timezone.utc)
    if event.rsvp_opens_at is not None and now < aware_utc(event.rsvp_opens_at):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="RSVP has not opened yet")
    if now >= aware_utc(event.rsvp_closes_at):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="RSVP has closed")
    if event.capacity is not None:
        groups = db.scalars(
            select(models.EventRegistration.companion_names).where(
                models.EventRegistration.event_id == event.id,
                models.EventRegistration.source.in_(("member", "guest")),
            )
        ).all()
        occupied = sum(1 + len(companions or []) for companions in groups)
        if occupied + requested_seats > event.capacity:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This event is full")


def occupied_seats_by_event(db: Session, event_ids: list[int]) -> dict[int, int]:
    """Count each registrant and their companions without exposing RSVP data."""
    if not event_ids:
        return {}
    occupied: dict[int, int] = {}
    rows = db.execute(
        select(
            models.EventRegistration.event_id,
            models.EventRegistration.companion_names,
        ).where(
            models.EventRegistration.event_id.in_(event_ids),
            models.EventRegistration.source.in_(("member", "guest")),
        )
    )
    for event_id, companions in rows:
        occupied[event_id] = occupied.get(event_id, 0) + 1 + len(companions or [])
    return occupied


def public_event_response(event: models.Event, occupied: int, now: datetime) -> dict:
    remaining = None if event.capacity is None else max(0, event.capacity - occupied)
    if event.rsvp_opens_at is not None and now < aware_utc(event.rsvp_opens_at):
        registration_status = "not_open"
    elif now >= aware_utc(event.rsvp_closes_at):
        registration_status = "closed"
    elif remaining == 0:
        registration_status = "full"
    else:
        registration_status = "open"
    return {
        **schemas.EventResponse.model_validate(event).model_dump(),
        "remaining_seats": remaining,
        "registration_status": registration_status,
    }


@router.get(
    "",
    response_model=list[schemas.PublicEventResponse],
)
@router.get("/", response_model=list[schemas.PublicEventResponse], include_in_schema=False)
def get_events(
    db: Session = Depends(get_db),
):
    stmt = (
        select(models.Event)
        .where(models.Event.is_published)
        .order_by(models.Event.starts_at)
    )

    events = db.scalars(stmt).all()
    occupied = occupied_seats_by_event(db, [event.id for event in events])
    now = datetime.now(timezone.utc)
    return [public_event_response(event, occupied.get(event.id, 0), now) for event in events]


@router.get(
    "/me/rsvps",
    response_model=list[schemas.MyEventRSVPResponse],
)
def get_my_rsvps(
    current_user: models.User = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    stmt = (
        select(models.EventRegistration)
        .options(selectinload(models.EventRegistration.event))
        .where(models.EventRegistration.user_id == current_user.id)
        .order_by(models.EventRegistration.created_at.desc())
    )

    return db.scalars(stmt).all()


@router.get(
    "/{event_id}",
    response_model=schemas.PublicEventResponse,
)
def get_event(
    event_id: int,
    db: Session = Depends(get_db),
):
    event = db.get(models.Event, event_id)

    if event is None or not event.is_published:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event not found",
        )

    occupied = occupied_seats_by_event(db, [event.id])
    return public_event_response(event, occupied.get(event.id, 0), datetime.now(timezone.utc))


@router.post(
    "/{event_id}/rsvp",
    response_model=schemas.EventRSVPResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_rsvp(
    event_id: int,
    payload: schemas.EventRSVPCreate | None = None,
    current_user: models.User = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    # Lock the event row while counting occupied seats so simultaneous
    # registrations cannot both claim the final place.
    event = db.scalar(
        select(models.Event)
        .where(models.Event.id == event_id)
        .with_for_update()
    )

    if event is None or not event.is_published:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event not found",
        )

    existing_rsvp = db.scalar(
        select(models.EventRegistration).where(
            models.EventRegistration.event_id == event_id,
            models.EventRegistration.user_id == current_user.id,
        )
    )

    if existing_rsvp is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Already RSVP'd",
        )

    companion_names = [name.strip() for name in (payload.companion_names if payload else []) if name.strip()]
    validate_registration(event, db, 1 + len(companion_names))

    rsvp = models.EventRegistration(
        event_id=event_id,
        source="member",
        user_id=current_user.id,
        ticket_code=generate_ticket_code(),
        companion_names=companion_names,
    )

    db.add(rsvp)
    db.commit()
    db.refresh(rsvp)

    return rsvp


@router.post(
    "/{event_id}/guest-rsvp",
    response_model=schemas.GuestEventRSVPResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_guest_rsvp(event_id: int, payload: schemas.GuestEventRSVPCreate, request: Request, db: Session = Depends(get_db)):
    guest_rsvp_ip_rate_limit(request)
    verify_turnstile(payload.turnstile_token, request.client.host if request.client else None)
    event = db.scalar(
        select(models.Event)
        .where(models.Event.id == event_id)
        .with_for_update()
    )
    if event is None or not event.is_published:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    attendee_email = str(payload.attendee_email).lower()
    if db.scalar(select(models.EventRegistration.ticket_code).where(
        models.EventRegistration.event_id == event_id,
        models.EventRegistration.source == "guest",
        models.EventRegistration.attendee_email == attendee_email,
    )) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This email is already registered for the event")
    validate_registration(event, db, 1 + len(payload.companion_names))
    record = models.EventRegistration(
        event_id=event_id,
        source="guest",
        ticket_code=generate_ticket_code(),
        attendee_name=payload.attendee_name.strip(),
        attendee_email=attendee_email,
        companion_names=[name.strip() for name in payload.companion_names if name.strip()],
        answers=payload.answers,
    )
    db.add(record)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This email is already registered for the event")
    db.refresh(record)
    return record


@router.delete("/{event_id}/guest-rsvp", status_code=status.HTTP_204_NO_CONTENT)
def cancel_guest_rsvp(event_id: int, email: str, ticket_code: str, db: Session = Depends(get_db)):
    record = db.scalar(select(models.EventRegistration).where(
        models.EventRegistration.event_id == event_id,
        models.EventRegistration.source == "guest",
        models.EventRegistration.attendee_email == email.lower(),
        models.EventRegistration.ticket_code == ticket_code.replace("-", "").upper(),
    ))
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Registration not found")
    if record.check_in is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot cancel after check-in")
    db.delete(record); db.commit()


@router.delete("/{event_id}/registration", status_code=status.HTTP_204_NO_CONTENT)
def cancel_registration(event_id: int, email: str, ticket_code: str, db: Session = Depends(get_db)):
    """Cancel either a guest or account RSVP using the ticket owner's email."""
    normalized_email = email.strip().lower()
    normalized_code = ticket_code.replace("-", "").strip().upper()
    if not normalized_email or not normalized_code:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Registration not found")

    registration = db.scalar(
        select(models.EventRegistration)
        .outerjoin(models.User, models.User.id == models.EventRegistration.user_id)
        .where(
            models.EventRegistration.event_id == event_id,
            models.EventRegistration.ticket_code == normalized_code,
            models.EventRegistration.source.in_(("member", "guest")),
            func.lower(
                func.coalesce(
                    models.EventRegistration.attendee_email,
                    models.User.email,
                )
            ) == normalized_email,
        )
    )
    if registration is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Registration not found")
    if registration.check_in is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot cancel after check-in")

    db.delete(registration)
    db.commit()


@router.delete(
    "/{event_id}/rsvp",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_rsvp(
    event_id: int,
    current_user: models.User = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    rsvp = db.scalar(
        select(models.EventRegistration).where(
            models.EventRegistration.event_id == event_id,
            models.EventRegistration.user_id == current_user.id,
        )
    )

    if rsvp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="RSVP not found",
        )

    db.delete(rsvp)
    db.commit()

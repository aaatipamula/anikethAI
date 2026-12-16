import json
import os
from datetime import datetime, timedelta, UTC
from os.path import join, dirname
from sqlalchemy import (
    BigInteger,
    Text,
    Integer,
    DateTime,
    select,
    update,
    delete,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.orm import DeclarativeBase, mapped_column, Session, Mapped
from discord.ext.commands import CommandError

from anthropic_chat import ChatMemory

_default_db = "sqlite:///" + join(dirname(__file__), "data", "bot.db")
engine = create_engine(os.getenv("DATABASE_URL", _default_db))

# Make this an env variable eventually
MEM_LEN = 12
DEFAULT_MONERS = 500


class BaseModel(DeclarativeBase): ...


class User(BaseModel):
    __tablename__ = "Users"

    id: Mapped[int] = mapped_column(BigInteger(), primary_key=True)
    memory: Mapped[str] = mapped_column(Text(), default="[]")
    moner: Mapped[int] = mapped_column(Integer(), default=DEFAULT_MONERS)
    last_reload: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(tz=UTC)
    )


class StarredMessage(BaseModel):
    __tablename__ = "StarredMessages"

    id: Mapped[int] = mapped_column(BigInteger(), primary_key=True)
    board_message: Mapped[int] = mapped_column(BigInteger())


class SentPost(BaseModel):
    __tablename__ = "SentPosts"

    id: Mapped[str] = mapped_column(Text(), primary_key=True)
    message_id: Mapped[int] = mapped_column(BigInteger())
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    channel_id: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(Text(), nullable=True)


def migrate_db() -> None:
    """Create tables and add columns introduced after a table was first created."""
    BaseModel.metadata.create_all(engine)
    existing = {c["name"] for c in inspect(engine).get_columns(SentPost.__tablename__)}
    new_columns = {"channel_id": "BIGINT", "content_hash": "TEXT"}
    # Quote identifiers so mixed-case table names match on case-sensitive
    # backends (Postgres folds unquoted names to lowercase).
    preparer = engine.dialect.identifier_preparer
    table = preparer.format_table(SentPost.__table__)
    with engine.begin() as conn:
        for name, col_type in new_columns.items():
            if name not in existing:
                conn.execute(
                    text(
                        f"ALTER TABLE {table} ADD COLUMN {preparer.quote(name)} {col_type}"
                    )
                )


###############
#  Starboard  #
###############


def get_board_message_id(_id: int) -> int:
    stmt = select(StarredMessage.board_message).where(StarredMessage.id == _id)
    with Session(engine) as session:
        result = session.execute(stmt).first()
    return result[0] if result else 0


def add_starred_message(_id: int, board_message: int):
    with Session(engine) as session:
        new_starred_msg = StarredMessage(id=_id, board_message=board_message)
        session.add(new_starred_msg)
        session.commit()


def remove_starred_message(_id: int):
    stmt = delete(StarredMessage).where(StarredMessage.id == _id)
    with Session(engine) as session:
        session.execute(stmt)
        session.commit()


###############
#  User Util  #
###############


def create_user(session: Session, _id: int) -> None:
    new_user = User(id=_id)
    session.add(new_user)
    session.commit()


#############
#  AI Chat  #
#############


_LEGACY_ROLES = {"human": "user", "ai": "assistant"}


def _load_messages(raw: str) -> list:
    """Parse stored memory, converting the old LangChain format if needed."""
    data = json.loads(raw or "[]")
    if not isinstance(data, list):
        return []
    messages = []
    for item in data:
        if "role" in item:
            messages.append({"role": item["role"], "content": item["content"]})
        elif item.get("type") in _LEGACY_ROLES:
            messages.append(
                {
                    "role": _LEGACY_ROLES[item["type"]],
                    "content": item["data"]["content"],
                }
            )
    return messages


def get_user_mem(_id: int) -> ChatMemory:
    stmt = select(User.memory).where(User.id == _id)
    messages = []
    with Session(engine) as session:
        result = session.execute(stmt).first()
        if result:
            messages = _load_messages(result[0])
        else:
            create_user(session, _id)

    return ChatMemory(messages, k=MEM_LEN)


def dump_user_mem(_id: int, memory: ChatMemory) -> None:
    memory_str = json.dumps(memory.messages)
    stmt = update(User).where(User.id == _id).values(memory=memory_str)
    with Session(engine) as session:
        session.execute(stmt)
        session.commit()


#############
#  Banking  #
#############


def get_user_moner(user_id: int) -> int:
    stmt = select(User.moner).where(User.id == user_id)
    with Session(engine) as session:
        result = session.execute(stmt).first()
        if result is None:
            create_user(session, user_id)
    return result[0] if result else DEFAULT_MONERS


def get_all_user_moner():
    stmt = select(User.id, User.moner).order_by(User.moner.desc()).limit(10)
    with Session(engine) as session:
        result = session.execute(stmt).fetchall()
    return result


def update_user_moner(user_id: int, amount: int) -> None:
    stmt = update(User).where(User.id == user_id).values(moner=amount)
    with Session(engine) as session:
        session.execute(stmt)
        session.commit()


def reload_user_account(user_id: int) -> int:
    get_user_info = select(User.moner, User.last_reload).where(User.id == user_id)
    reload_amount = 0

    with Session(engine) as session:
        user_info = session.execute(get_user_info).first()

        if user_info is None:
            create_user(session, user_id)
            return DEFAULT_MONERS

        user_moner, user_last_reloaded = user_info
        # SQLite drops tzinfo; stored values are UTC
        if user_last_reloaded.tzinfo is None:
            user_last_reloaded = user_last_reloaded.replace(tzinfo=UTC)

        # Reloaded amount is 1/2 the default loaded amount
        if datetime.now(tz=UTC) > user_last_reloaded + timedelta(days=1):
            total_moner = user_moner + (DEFAULT_MONERS >> 1)
            stmt = (
                update(User)
                .where(User.id == user_id)
                .values(moner=total_moner, last_reload=datetime.now(tz=UTC))
            )
            session.execute(stmt)
            session.commit()
            reload_amount = DEFAULT_MONERS >> 1

    return reload_amount


def get_user_bank_info(user_id: int) -> tuple[datetime, int]:
    stmt = select(User.last_reload, User.moner).where(User.id == user_id)
    with Session(engine) as session:
        result = session.execute(stmt).first()
    if result is None:
        raise CommandError(f"User with ID {user_id} does not have a bank account!")
    return result._tuple()


###################
#  Post Tracking  #
###################


def get_sent_post(post_id: str) -> SentPost | None:
    with Session(engine) as session:
        post = session.get(SentPost, post_id)
        if post:
            session.expunge(post)
        return post


def add_sent_post(
    post_id: str,
    message_id: int,
    channel_id: int,
    content_hash: str,
    sent_at: datetime,
) -> None:
    with Session(engine) as session:
        session.add(
            SentPost(
                id=post_id,
                message_id=message_id,
                channel_id=channel_id,
                content_hash=content_hash,
                sent_at=sent_at,
            )
        )
        session.commit()


def update_sent_post_hash(post_id: str, content_hash: str) -> None:
    stmt = (
        update(SentPost).where(SentPost.id == post_id).values(content_hash=content_hash)
    )
    with Session(engine) as session:
        session.execute(stmt)
        session.commit()

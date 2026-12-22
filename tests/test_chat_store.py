from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy.orm import sessionmaker

from app.agent.store import ChatError, DailyLimit, begin_turn, finish_turn, history, reserve_call
from app.db import make_engine
from tests.test_transactions import sessions as sessions


def test_chat_ownership_and_continuation(sessions):
    turn = begin_turn(sessions, 1, None, "find dosa", 10)
    with pytest.raises(ChatError) as busy:
        begin_turn(sessions, 1, turn.chat_id, "second", 10)
    assert busy.value.status == 409
    finish_turn(sessions, turn, "What price?", {}, None, True)
    with sessions() as db:
        with pytest.raises(ChatError) as missing:
            history(db, 2, turn.chat_id)
        assert missing.value.status == 404
        engine = make_engine(db.get_bind().url.render_as_string(hide_password=False))
    try:
        another = sessionmaker(engine)
        continued = begin_turn(another, 1, turn.chat_id, "300", 10)
        assert continued.asked
        assert [m["text"] for m in continued.history] == ["find dosa", "What price?"]
    finally:
        engine.dispose()


def test_daily_budget_is_atomic(sessions):
    def reserve(_):
        try:
            reserve_call(sessions, 2)
            return True
        except DailyLimit:
            return False

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(reserve, range(5))) == 2

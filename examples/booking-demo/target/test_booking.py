"""Exercise the sample independently of the synthetic evidence."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from booking.service import Room


def test_book():
    assert Room().book(9, 11)


def test_cancel():
    room = Room()
    assert room.book(9, 11)
    assert room.cancel(9, 11)


def test_missing():
    assert not Room().cancel(9, 11)


def test_zero_duration():
    assert not Room().book(9, 9)


def test_reversed():
    assert not Room().book(11, 9)


def test_negative():
    assert not Room().book(-1, 9)


def test_late():
    assert not Room().book(23, 25)


def test_whole_day():
    assert Room().book(0, 24)


def test_adjacent():
    room = Room()
    assert room.book(9, 11)
    assert room.book(11, 13)


def test_concurrent():
    room = Room()
    gate = Barrier(2)

    def request():
        gate.wait(timeout=5)
        return room.book(9, 11)

    with ThreadPoolExecutor(2) as pool:
        responses = [pool.submit(request) for _ in range(2)]
        assert sorted(response.result() for response in responses) == [False, True]


def test_overlap():
    room = Room()
    assert room.book(9, 11)
    assert not room.book(10, 12)


def test_rebook():
    room = Room()
    assert room.book(9, 11)
    assert room.cancel(9, 11)
    assert room.book(9, 11)

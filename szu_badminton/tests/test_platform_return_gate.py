from types import SimpleNamespace


def test_reopening_completed_pairing_does_not_redirect_management_page_again():
    from utils.platform_pairing import PairingReturnGate
    pair=SimpleNamespace(generation='old',completed=True)
    gate=PairingReturnGate(pair)
    assert not gate.consume(pair)
    pair.generation='new';pair.completed=False;gate.arm(pair)
    assert not gate.consume(pair)
    pair.completed=True
    assert gate.consume(pair)
    assert not gate.consume(pair)


def test_page_refresh_while_waiting_still_observes_real_completion_once():
    from utils.platform_pairing import PairingReturnGate
    pair=SimpleNamespace(generation='pending',completed=False)
    gate=PairingReturnGate(pair)
    pair.completed=True
    assert gate.consume(pair)

import pytest

from focuslock.state import AppState, InvalidTransition, StateMachine


def test_fluxo_feliz_do_documento():
    fsm = StateMachine()
    assert fsm.state is AppState.IDLE
    fsm.transition(AppState.CONFIGURING)
    fsm.transition(AppState.READY)
    fsm.transition(AppState.ACTIVE_SESSION)
    fsm.transition(AppState.BREAK)
    fsm.transition(AppState.ACTIVE_SESSION)
    fsm.transition(AppState.COMPLETED)
    fsm.transition(AppState.IDLE)
    assert fsm.state is AppState.IDLE
    assert len(fsm.history()) == 7


def test_transicao_invalida_e_rejeitada():
    fsm = StateMachine()
    with pytest.raises(InvalidTransition):
        fsm.transition(AppState.ACTIVE_SESSION)
    assert fsm.state is AppState.IDLE


def test_recuperacao_pode_ir_para_activo_ou_concluido():
    fsm = StateMachine(AppState.RECOVERY)
    assert fsm.can(AppState.ACTIVE_SESSION)
    fsm.transition(AppState.ACTIVE_SESSION)
    assert fsm.state is AppState.ACTIVE_SESSION


def test_erro_de_protecao_preserva_sessao():
    fsm = StateMachine(AppState.ACTIVE_SESSION)
    fsm.transition(AppState.ERROR)
    assert fsm.can(AppState.INTERRUPTED)
    with pytest.raises(InvalidTransition):
        fsm.transition(AppState.COMPLETED)

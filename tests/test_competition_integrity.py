import pytest
import httpx
from app.main import app
from app.manager import MatchManager
from app.storage import MatchStorage


@pytest.mark.asyncio
async def test_assigned_seat_rejects_passcodes_and_accepts_team_key(tmp_path):
    manager = MatchManager(storage=MatchStorage(tmp_path / 'assigned.db'))
    app.state.manager = manager
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        team = (await client.post('/api/teams/register', json={'team_name':'Alpha Team'})).json()
        match = (await client.post('/api/matches', json={'white_team_id':team['team_id'], 'black_name':'Opponent', 'white_passcode':'legacy-pass', 'untimed':True})).json()
        mid = match['match']['match_id']
        assert match['white_passcode'] is None
        # Simulate an existing record from the previous release.
        manager.sessions[mid].white_passcode = 'legacy-pass'
        assert (await client.post(f'/api/matches/{mid}/join', json={'passcode':'legacy-pass'})).status_code == 401
        assert (await client.post(f'/api/matches/{mid}/moves', json={'move':'e2e4'}, headers={'Authorization':'Bearer legacy-pass'})).status_code == 401
        assert (await client.get('/api/lookup', params={'code':'legacy-pass'})).status_code == 404
        joined = await client.post(f'/api/matches/{mid}/join', json={'team_key':team['team_key'],'side':'white'})
        assert joined.status_code == 200
        assert (await client.post(f'/api/matches/{mid}/moves', json={'move':'e2e4'}, headers={'Authorization':'Bearer '+joined.json()['player_token']})).status_code == 200
    manager.shutdown()


@pytest.mark.asyncio
async def test_aborting_linked_blitz_aborts_parent(tmp_path):
    manager = MatchManager(storage=MatchStorage(tmp_path / 'abort.db'))
    app.state.manager = manager
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        match = (await client.post('/api/matches',json={'white_name':'White','black_name':'Black','untimed':True,'start_fen':'7k/5Q2/6K1/8/8/8/8/8 w - - 0 1'})).json()
        mid = match['match']['match_id']
        drawn = (await client.post(f'/api/matches/{mid}/moves', json={'move':'f7e6'},headers={'Authorization':'Bearer '+match['white_token']})).json()
        child = drawn['tiebreak_match_id']
        assert child
        attempt = await client.post(f'/api/matches/{child}/abort',headers={'Authorization':'Bearer '+match['white_token']})
        assert attempt.status_code == 409
        result = await client.post(f'/api/matches/{child}/abort',headers={'Authorization':'Bearer '+match['admin_token']})
        assert result.status_code == 200 and result.json()['status'] == 'aborted'
        root = (await client.get(f'/api/matches/{mid}')).json()
        assert root['status'] == 'aborted' and not root['clock']['running']
        assert manager.sessions[child].timeout_task is None
    manager.shutdown()
    reloaded = MatchManager(storage=MatchStorage(tmp_path / 'abort.db'))
    reloaded.load_from_storage()
    assert reloaded.sessions[mid].status.value == 'aborted'
    assert reloaded.sessions[child].status.value == 'aborted'
    reloaded.shutdown()


@pytest.mark.asyncio
async def test_archive_blocks_mutation_and_restore_resumes_clock(tmp_path):
    manager = MatchManager(storage=MatchStorage(tmp_path / 'archive.db'))
    app.state.manager = manager
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        match = (await client.post('/api/matches', json={'white_name':'White','black_name':'Black','initial_ms':60_000,'clock_start_mode':'both_joined'})).json()
        mid = match['match']['match_id']
        admin={'Authorization':'Bearer '+match['admin_token']}
        white={'Authorization':'Bearer '+match['white_token']}
        assert (await client.delete(f'/api/matches/{mid}',headers=admin)).status_code == 200
        for endpoint, body in [('moves', {'move':'e2e4'}), ('join', {'side':'white'}), ('resign',{}), ('draw/claim',{}), ('draw/offer',{}), ('undo',{}), ('abort',{})]:
            response = await client.post(f'/api/matches/{mid}/{endpoint}',json=body,headers=white)
            assert response.status_code == 409, (endpoint,response.text)
            assert response.json()['code'] == 'MATCH_ARCHIVED'
        assert manager.sessions[mid].engine.ply == 0
        assert (await client.post(f'/api/admin/matches/{mid}/restore')).status_code == 200
        assert manager.sessions[mid].clock.running
        assert (await client.post(f'/api/matches/{mid}/moves',json={'move':'e2e4'},headers=white)).status_code == 200
    manager.shutdown()


@pytest.mark.asyncio
async def test_draw_claim_requires_side_to_move(tmp_path):
    manager = MatchManager(storage=MatchStorage(tmp_path / 'draw.db'))
    app.state.manager = manager
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        match = (await client.post('/api/matches',json={'white_name':'White','black_name':'Black','untimed':True,'start_fen':'7k/8/8/8/8/8/6R1/6K1 w - - 100 51'})).json()
        mid=match['match']['match_id']
        black={'Authorization':'Bearer '+match['black_token']}; white={'Authorization':'Bearer '+match['white_token']}
        invalid=await client.post(f'/api/matches/{mid}/draw/claim',headers=black)
        assert invalid.status_code == 409 and invalid.json()['code'] == 'NOT_YOUR_TURN'
        assert manager.sessions[mid].status.value == 'active'
        valid=await client.post(f'/api/matches/{mid}/draw/claim',headers=white)
        assert valid.status_code == 200 and valid.json()['tiebreak_match_id']
    manager.shutdown()


@pytest.mark.asyncio
async def test_archiving_active_linked_match_locks_parent_and_child(tmp_path):
    manager = MatchManager(storage=MatchStorage(tmp_path / 'linked-archive.db'))
    app.state.manager = manager
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        match = (await client.post('/api/matches',json={'white_name':'White','black_name':'Black','start_fen':'7k/5Q2/6K1/8/8/8/8/8 w - - 0 1'})).json()
        root = match['match']['match_id']; white = {'Authorization':'Bearer '+match['white_token']}
        child = (await client.post(f'/api/matches/{root}/moves',json={'move':'f7e6'},headers=white)).json()['tiebreak_match_id']
        assert (await client.delete(f'/api/matches/{root}',headers={'Authorization':'Bearer '+match['admin_token']})).status_code == 200
        assert manager.sessions[root].deleted_at_iso == manager.sessions[child].deleted_at_iso
        assert (await client.post(f'/api/matches/{child}/moves',json={'move':'e2e4'},headers=white)).json()['code'] == 'MATCH_ARCHIVED'
        assert (await client.post(f'/api/admin/matches/{root}/restore')).status_code == 200
        assert manager.sessions[root].deleted_at_iso is None and manager.sessions[child].deleted_at_iso is None
        assert (await client.post(f'/api/matches/{child}/moves',json={'move':'e2e4'},headers=white)).status_code == 200
    manager.shutdown()


@pytest.mark.asyncio
async def test_reload_repairs_preexisting_or_interrupted_linked_abort(tmp_path):
    from app.models import CreateMatchRequest
    path = tmp_path / 'legacy-abort.db'
    manager = MatchManager(storage=MatchStorage(path))
    match = await manager.create_match(CreateMatchRequest(white_name='White', black_name='Black', untimed=True,
                      start_fen='7k/5Q2/6K1/8/8/8/8/8 w - - 0 1'))
    root = match.match.match_id
    child = (await manager.submit_move(root, match.white_token, 'f7e6')).tiebreak_match_id
    # Model a legacy partial abort in SQLite, with the parent still active.
    manager._abort_session(manager.sessions[child], manager.sessions[child].updated_at_iso)
    assert manager.sessions[root].status.value == 'active'
    manager.shutdown()
    restored = MatchManager(storage=MatchStorage(path))
    try:
        restored.load_from_storage()
        assert restored.sessions[root].status.value == 'aborted'
        assert restored.sessions[child].status.value == 'aborted'
        assert restored.sessions[root].timeout_task is None
    finally:
        restored.shutdown()

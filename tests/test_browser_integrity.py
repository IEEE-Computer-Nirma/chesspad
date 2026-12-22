"""Optional end-to-end browser regression. Install Playwright and Chromium to run."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
import pytest


def test_team_name_is_literal_and_assigned_seats_can_join(tmp_path):
    playwright = pytest.importorskip('playwright.sync_api')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    env = dict(os.environ, CHESS_DB_PATH=str(tmp_path / 'browser.db'), HF_TOKEN='', HF_DATASET_REPO='',
               ADMIN_API_KEY='local-test-only', CHESS_COMPETITION_SECURITY='1')
    proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', str(port)],
                            cwd=Path(__file__).resolve().parents[1], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                if httpx.get(base + '/health', timeout=.5).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(.1)
        else:
            pytest.fail('Local server did not start')
        name = '<b data-marker="user">Alpha</b>'
        team = httpx.post(base + '/api/teams/register', json={'team_name': name})
        team.raise_for_status()
        result = httpx.post(base + '/api/matches', json={'white_team_id': team.json()['team_id'], 'black_name': 'Opponent', 'untimed': True},
                            headers={'X-Admin-Key': 'local-test-only'})
        result.raise_for_status()
        mid = result.json()['match']['match_id']
        with playwright.sync_playwright() as pw:
            executable = os.environ.get('CHESSPAD_TEST_BROWSER_EXECUTABLE')
            try:
                browser = pw.chromium.launch(headless=True, executable_path=executable)
            except playwright.Error as error:
                if 'Executable doesn\'t exist' in str(error) and not executable:
                    pytest.skip('Install Playwright Chromium to run the browser regression')
                raise
            try:
                page = browser.new_page()
                page.goto(base + '/')
                page.locator('#live-matches-tbody').get_by_text(name, exact=True).wait_for()
                assert page.locator('[data-marker="user"]').count() == 0
                page.goto(base + '/match/' + mid)
                page.locator('#broadcast-title').get_by_text(name + ' vs Opponent', exact=True).wait_for()
                assert page.locator('[data-marker="user"]').count() == 0
                page.goto(base + '/admin')
                page.evaluate("sessionStorage.setItem('chesspad_admin_key','local-test-only')")
                page.reload()
                page.locator('#admin-teams-tbody').get_by_text(name, exact=True).wait_for(state='attached')
                assert page.locator('[data-marker="user"]').count() == 0

                other = httpx.post(base + '/api/teams/register', json={'team_name': 'Second Team'})
                other.raise_for_status()
                assigned = httpx.post(base + '/api/matches', json={
                    'white_team_id': team.json()['team_id'], 'black_team_id': other.json()['team_id'],
                    'untimed': True,
                }, headers={'X-Admin-Key': 'local-test-only'})
                assigned.raise_for_status()
                assigned_id = assigned.json()['match']['match_id']
                url = base + '/match/' + assigned_id

                page.evaluate("(team) => localStorage.setItem('chesspad_team', JSON.stringify(team))", team.json())
                page.goto(url)
                page.locator('#match-status-banner').get_by_text('Waiting for players', exact=True).wait_for()
                page.get_by_role('button', name='Join Match').click()
                page.locator('#match-status-banner').get_by_text('Waiting for opponent...', exact=True).wait_for()

                black_page = browser.new_page()
                black_page.goto(base + '/')
                black_page.evaluate("(team) => localStorage.setItem('chesspad_team', JSON.stringify(team))", other.json())
                black_page.goto(url)
                black_page.get_by_role('button', name='Join Match').click()
                black_page.locator('#match-status-banner').get_by_text('WHITE to move', exact=True).wait_for()
                page.locator('#match-status-banner').get_by_text('WHITE to move', exact=True).wait_for()
            finally:
                browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)

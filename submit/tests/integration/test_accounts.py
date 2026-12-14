import pymysql
import pytest

from backend.auth import matches
from backend.db import transaction

API = "/api/v1"
ACCOUNTS = API + "/admin/student-accounts"
AUTH = API + "/auth"
THESIS = API + "/me/graduation"
PASSWORD = "example-test-password"


def data(response, status=200):
    assert response.status_code == status, response.text
    return response.json()["data"]


def test_admin_opens_and_locks_shared_student_account(client):
    admin, other = client("jw_admin"), client("T1")
    payload = {"student_no": "S3", "login_name": "new-student", "password": PASSWORD}
    assert other.post(ACCOUNTS, json=payload).status_code == 403
    assert admin.post(ACCOUNTS, json={**payload, "student_no": "MISSING"}).status_code == 404
    row = data(admin.post(ACCOUNTS, json=payload), 201)
    account_id = row["account_id"]
    assert row["student_no"] == "S3"
    assert row["has_password"] == 1 and row["last_login_at"] is None
    assert "password_hash" not in row
    assert admin.post(ACCOUNTS, json=payload).status_code == 409
    assert admin.post(ACCOUNTS, json={**payload, "login_name": "alternate"}).status_code == 409

    student1, student2 = client("new-student"), client("new-student")
    assert data(student1.get(AUTH + "/me"))["roles"] == ["STUDENT"]
    assert data(student1.get(THESIS)) is None
    assert data(student1.get(API + "/catalog/terms"))[0]["start_date"]
    assert data(admin.get(ACCOUNTS, params={"student_no": "S3"}))[0]["last_login_at"] is not None
    with transaction() as db:
        db.execute("SELECT password_hash FROM user_account WHERE account_id=%s", (account_id,))
        assert matches(PASSWORD, db.fetchone()["password_hash"])
        db.callproc("sp_sel_require_student", (account_id, "S3", "合库验收"))
        with pytest.raises(pymysql.OperationalError, match="本人"):
            db.callproc("sp_sel_require_student", (account_id, "S2", "合库验收"))

    state_url = f"{ACCOUNTS}/{account_id}/state"
    assert data(admin.patch(state_url, json={"state": "LOCKED"}))["account_state"] == "LOCKED"
    assert student1.get(THESIS).status_code == student2.get(THESIS).status_code == 401
    assert client().post(AUTH + "/login", json={"login_name": "new-student", "password": PASSWORD}).status_code == 401
    with transaction() as db:
        with pytest.raises(pymysql.OperationalError, match="本人"):
            db.callproc("sp_sel_require_student", (account_id, "S3", "合库验收"))
    assert data(admin.patch(state_url, json={"state": "ACTIVE"}))["account_state"] == "ACTIVE"
    assert student1.get(THESIS).status_code == student2.get(THESIS).status_code == 401
    assert data(client("new-student").get(THESIS)) is None
    admin_id = data(admin.get(AUTH + "/me"))["account_id"]
    with transaction() as db:
        db.execute("""SELECT actor_id,action_code FROM operation_log
                      WHERE target_kind='user_account' AND target_ref=%s ORDER BY log_id""", (str(account_id),))
        assert [(row["actor_id"], row["action_code"]) for row in db.fetchall()] == [
            (admin_id, "CREATE_STUDENT_ACCOUNT"),
            (admin_id, "LOCK_STUDENT_ACCOUNT"),
            (admin_id, "UNLOCK_STUDENT_ACCOUNT"),
        ]


def test_existing_identity_without_password_can_be_provisioned(client):
    admin, anonymous = client("jw_admin"), client()
    original, = data(admin.get(ACCOUNTS, params={"student_no": "S4"}))
    assert original["has_password"] == 0
    assert anonymous.post(AUTH + "/login", json={"login_name": "S4", "password": PASSWORD}).status_code == 401
    row = data(admin.post(ACCOUNTS, json={"student_no": "S4", "login_name": "S4", "password": PASSWORD}), 201)
    assert row["account_id"] == original["account_id"]
    assert data(client("S4").get(AUTH + "/me"))["student_no"] == "S4"

    with transaction() as db:
        with pytest.raises(pymysql.OperationalError) as invalid:
            db.execute("""INSERT INTO user_account(login_name,role_code,password_hash)
                          VALUES ('invalid-identity','STUDENT','not-a-real-hash')""")
        assert invalid.value.args[0] == 3819


def test_logout_and_password_change_revoke_sessions(client):
    first, second, third = (client("S1") for _ in range(3))
    csrf = first.headers.pop("X-CSRF-Token")
    assert first.delete(AUTH + "/session").status_code == 403
    data(first.delete(AUTH + "/session", headers={"X-CSRF-Token": csrf}))
    assert first.get(AUTH + "/me").status_code == 401
    assert second.get(AUTH + "/me").status_code == third.get(AUTH + "/me").status_code == 200

    password = "updated-example-password"
    data(second.patch(AUTH + "/password", json={"old_password": PASSWORD, "new_password": password}))
    assert second.get(AUTH + "/me").status_code == third.get(AUTH + "/me").status_code == 401
    assert client().post(AUTH + "/login", json={"login_name": "S1", "password": PASSWORD}).status_code == 401
    account_id = data(client("S1", password).get(AUTH + "/me"))["account_id"]
    with transaction() as db:
        db.execute("""SELECT action_code,target_ref FROM operation_log
                      WHERE actor_id=%s AND target_kind='user_account' ORDER BY log_id""", (account_id,))
        assert db.fetchone() == {"action_code": "CHANGE_PASSWORD", "target_ref": str(account_id)}

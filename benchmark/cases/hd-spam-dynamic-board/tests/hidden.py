from helpdesk.board import board


def test_spam_column(conn):
    assert "spam" in board(conn)

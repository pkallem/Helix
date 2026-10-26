from helpdesk.export import export_csv
from helpdesk.tickets import create_ticket


def test_export_of_one_ticket(conn):
    create_ticket(conn, "Printer", "ann@example.com")
    assert export_csv(conn) == "id,title,status\n1,Printer,open\n"

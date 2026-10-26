import csv

FIELDS = ["name", "packets", "year"]


class Store:
    """The seeds in the drawer, kept in a CSV file."""

    def __init__(self, path):
        self.path = path
        self.rows = []
        try:
            with open(path, newline="") as f:
                for row in csv.DictReader(f):
                    self.rows.append({"name": row["name"], "packets": int(row["packets"]), "year": int(row["year"])})
        except FileNotFoundError:
            pass

    def save(self):
        with open(self.path, "w", newline="") as f:
            out = csv.DictWriter(f, FIELDS)
            out.writeheader()
            out.writerows(self.rows)

    def find(self, name):
        for row in self.rows:
            if row["name"] == name:
                return row
        raise LookupError(f"no seeds called {name}")

    def add(self, name, packets, year):
        self.rows.append({"name": name, "packets": packets, "year": year})

    def take(self, name, packets):
        """Remove packets and return how many are left."""
        row = self.find(name)
        if packets > row["packets"]:
            raise ValueError(f"only {row['packets']} packets of {name}")
        row["packets"] -= packets
        return row["packets"]

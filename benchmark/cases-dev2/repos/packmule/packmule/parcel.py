from dataclasses import dataclass


@dataclass(frozen=True)
class Parcel:
    weight_kg: float
    size_cm: tuple = (10, 10, 10)
    value: float = 0

    def billable_kg(self, divisor):
        length, width, height = self.size_cm
        return max(self.weight_kg, length * width * height / divisor)

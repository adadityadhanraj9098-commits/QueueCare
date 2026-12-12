
import csv
import random
import os
from datetime import datetime, timedelta

random.seed(42)

DEPARTMENTS = {
    "General Medicine": 18,
    "Cardiology": 30,
    "Orthopedic": 25,
    "Dermatology": 15,
    "Pediatrics": 20,
}

def generate_wait_time(
    department,
    booking_hour,
    booking_weekday,
    patients_ahead,
    serving_count,
    available_doctors
):
    # Synthetic data generation logic.
    # These are simulated values, not real hospital measurements.

    base_time = DEPARTMENTS[department]

    peak_hour_factor = (
        1.25 if booking_hour in [9, 10, 11, 17, 18] else 1.0
    )

    weekday_factor = 1.15 if booking_weekday == 0 else 1.0

    doctors = max(available_doctors, 1)

    workload = patients_ahead + serving_count

    estimated_wait = (
        workload * base_time / doctors
    ) * peak_hour_factor * weekday_factor

    noise = random.uniform(-5, 5)

    actual_wait = max(0, estimated_wait + noise)

    return round(actual_wait, 2)


def generate_dataset(total_records=3000):
    rows = []

    for _ in range(total_records):
        department = random.choice(list(DEPARTMENTS.keys()))

        booking_hour = random.randint(8, 20)
        booking_weekday = random.randint(0, 6)

        patients_ahead = random.randint(0, 20)
        serving_count = random.randint(0, 3)
        available_doctors = random.randint(1, 4)

        actual_wait = generate_wait_time(
            department,
            booking_hour,
            booking_weekday,
            patients_ahead,
            serving_count,
            available_doctors
        )

        rows.append({
            "department": department,
            "booking_hour": booking_hour,
            "booking_weekday": booking_weekday,
            "patients_ahead": patients_ahead,
            "serving_count": serving_count,
            "available_doctors": available_doctors,
            "actual_wait_minutes": actual_wait
        })

    return rows


if __name__ == "__main__":
    output_dir = os.path.dirname(os.path.abspath(__file__))
    output_file = os.path.join(
        output_dir,
        "queue_training_data.csv"
    )

    dataset = generate_dataset()

    with open(output_file, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=dataset[0].keys()
        )

        writer.writeheader()
        writer.writerows(dataset)

    print("Dataset generated successfully!")
    print("Total records:", len(dataset))
    print("Saved at:", output_file)

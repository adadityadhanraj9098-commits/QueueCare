
import os
import joblib
import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

MODEL_PATH = os.path.join(
    BASE_DIR, "queuecare_wait_model.pkl"
)

model = joblib.load(MODEL_PATH)

patient_data = pd.DataFrame([{
    "department": "Cardiology",
    "booking_hour": 10,
    "booking_weekday": 1,
    "patients_ahead": 5,
    "serving_count": 1,
    "available_doctors": 2
}])

prediction = model.predict(patient_data)[0]

print("--------------------------------")
print("QueueCare ML Prediction")
print("--------------------------------")
print("Department: Cardiology")
print("Patients Ahead: 5")
print("Predicted Waiting Time:", round(max(0, prediction), 2), "minutes")
print("--------------------------------")

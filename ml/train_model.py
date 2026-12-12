
import os
import pandas as pd
import joblib

from sklearn.model_selection import train_test_split
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder
from sklearn.pipeline import Pipeline
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score


BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DATASET_PATH = os.path.join(
    BASE_DIR, "queue_training_data.csv"
)

MODEL_PATH = os.path.join(
    BASE_DIR, "queuecare_wait_model.pkl"
)

FEATURES = [
    "department",
    "booking_hour",
    "booking_weekday",
    "patients_ahead",
    "serving_count",
    "available_doctors"
]

TARGET = "actual_wait_minutes"


def train_model():

    if not os.path.exists(DATASET_PATH):
        raise FileNotFoundError(
            "Training dataset not found: " + DATASET_PATH
        )

    data = pd.read_csv(DATASET_PATH)

    if data.empty:
        raise ValueError("Training dataset is empty.")

    if data[FEATURES + [TARGET]].isnull().any().any():
        raise ValueError("Dataset contains missing values.")

    X = data[FEATURES]
    y = data[TARGET]

    X_train, X_test, y_train, y_test = train_test_split(
        X,
        y,
        test_size=0.20,
        random_state=42
    )

    preprocessing = ColumnTransformer(
        transformers=[
            (
                "department_encoder",
                OneHotEncoder(handle_unknown="ignore"),
                ["department"]
            )
        ],
        remainder="passthrough"
    )

    model = Pipeline(
        steps=[
            ("preprocessor", preprocessing),
            (
                "regressor",
                RandomForestRegressor(
                    n_estimators=200,
                    max_depth=12,
                    random_state=42,
                    n_jobs=-1
                )
            )
        ]
    )

    print("Training Random Forest model...")

    model.fit(X_train, y_train)

    predictions = model.predict(X_test)

    mae = mean_absolute_error(y_test, predictions)
    rmse = mean_squared_error(y_test, predictions) ** 0.5
    r2 = r2_score(y_test, predictions)

    joblib.dump(model, MODEL_PATH)

    print("\nModel training completed!")
    print("--------------------------------")
    print("Total records:", len(data))
    print("Training records:", len(X_train))
    print("Testing records:", len(X_test))
    print("Mean Absolute Error:", round(mae, 2), "minutes")
    print("Root Mean Squared Error:", round(rmse, 2))
    print("R2 Score:", round(r2, 4))
    print("--------------------------------")
    print("Model saved at:", MODEL_PATH)


if __name__ == "__main__":
    train_model()

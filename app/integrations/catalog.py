"""Integrations offered to users, and the data types each provides."""

CATALOGUE = [
    {
        "source":      "hevy",
        "label":       "Hevy",
        "description": "Workouts, sets, 1RM progression",
        "auth_type":   "oauth",
        "data_types":  ["strength_workouts"],
        "env_key":     None,
    },
    # DISABLED: Strong — uncomment to re-enable
    # {
    #     "source":      "strong",
    #     "label":       "Strong",
    #     "description": "Strength workout history — CSV export",
    #     "auth_type":   "upload",
    #     "data_types":  ["strength_workouts"],
    #     "env_key":     None,
    # },
    {
        "source":      "whoop",
        "label":       "Whoop",
        "description": "HRV, sleep architecture, recovery scores, cardio",
        "auth_type":   "oauth",
        "data_types":  ["sleep", "hrv_recovery", "activities"],
        "env_key":     "WHOOP_CLIENT_ID",
    },
    # DISABLED: Oura — uncomment to re-enable
    # {
    #     "source":      "oura",
    #     "label":       "Oura",
    #     "description": "Sleep, HRV, readiness score",
    #     "auth_type":   "oauth",
    #     "data_types":  ["sleep", "hrv_recovery"],
    #     "env_key":     "OURA_CLIENT_ID",
    # },
    # DISABLED: Apple Health — uncomment to re-enable
    # {
    #     "source":      "apple_health",
    #     "label":       "Apple Health",
    #     "description": "All domains — export from the Health app",
    #     "auth_type":   "upload",
    #     "data_types":  ["sleep", "hrv_recovery", "strength_workouts", "activities", "body_composition", "nutrition"],
    #     "env_key":     None,
    # },
    {
        "source":      "withings",
        "label":       "Withings",
        "description": "Weight, body fat percentage",
        "auth_type":   "oauth",
        "data_types":  ["body_composition"],
        "env_key":     "WITHINGS_CLIENT_ID",
    },
    {
        "source":      "cronometer",
        "label":       "Cronometer",
        "description": "Macros, vitamins, minerals — CSV upload",
        "auth_type":   "upload",
        "data_types":  ["nutrition"],
        "env_key":     None,
    },
    # Disabling for now
    # {
    #     "source":      "bloodwork",
    #     "label":       "Bloodwork",
    #     "description": "Lab results — PDF or photo upload",
    #     "auth_type":   "upload",
    #     "data_types":  ["bloodwork"],
    #     "env_key":     None,
    # },
]

DATA_TYPE_LABELS = {
    "sleep":             "Sleep",
    "hrv_recovery":      "HRV & Recovery",
    "strength_workouts": "Strength Training",
    "activities":   "Cardio",
    "body_composition":  "Body Composition",
    "nutrition":         "Nutrition",
}

SOURCE_META = {e["source"]: e for e in CATALOGUE}

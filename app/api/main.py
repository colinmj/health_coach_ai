from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.routers import auth, chat, oauth, sessions, sync, goals, insights, integrations, profile
from api.routers import stripe as stripe_router
from api.routers import user as user_router
from api.routers import workout_builder as workout_builder_router
from api.routers import manual_workout as manual_workout_router
from api.routers import progress_photos as progress_photos_router
from api.routers import workouts as workouts_router
from api.routers import hevy_webhook as hevy_webhook_router
from api.routers import form_analysis as form_analysis_router

load_dotenv()

# redirect_slashes=False: Hevy won't follow 307 redirects, so a trailing-slash
# request must not be redirected — it should just match (or 404).
app = FastAPI(title="Health Coach AI", redirect_slashes=False)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(oauth.router)
app.include_router(chat.router)
app.include_router(sessions.router)
app.include_router(sync.router)
app.include_router(goals.router)
app.include_router(insights.router)
app.include_router(integrations.router)
app.include_router(profile.router)
app.include_router(stripe_router.router)
app.include_router(user_router.router)
app.include_router(workout_builder_router.router)
app.include_router(manual_workout_router.router)
app.include_router(progress_photos_router.router)
app.include_router(workouts_router.router)
app.include_router(hevy_webhook_router.router)
app.include_router(form_analysis_router.router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}

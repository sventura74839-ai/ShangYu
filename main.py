import uvicorn
from app.app import app
from engines.contracts.settings import get_settings

uvicorn.run(app=app,host=get_settings().HOST,port=get_settings().PORT)
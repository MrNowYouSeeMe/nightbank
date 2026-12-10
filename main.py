import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response

from nightbank.compiler import Compiler
from nightbank.contract import Rejected, read_event
from nightbank.session import Reply, Sessions


def create_app(compiler: Compiler | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(api: FastAPI):
        pool = Sessions(compiler if compiler is not None else Compiler(
            enable_openai=os.environ.get('NIGHTBANK_OPENAI', '1') != '0'))
        api.state.sessions = pool
        try:
            yield
        finally:
            await pool.close()

    api = FastAPI(title='Night Watch', docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @api.get('/health')
    async def health() -> dict[str, str]:
        return {'status': 'ok'}

    @api.post('/decide')
    async def decide(request: Request) -> Response:
        received = asyncio.get_running_loop().time()
        try:
            event = read_event(await request.body())
            answer = await request.app.state.sessions.answer(event, received)
        except Rejected as error:
            answer = Reply.error(error.status, error.code)
        return Response(answer.body, status_code=answer.status, media_type='application/json')

    return api


app = create_app()

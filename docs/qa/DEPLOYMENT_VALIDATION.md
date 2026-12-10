# Deployment validation

**Release classification: LOCALLY VERIFIED, public Render deployment BLOCKED.** The team repository exposes no deployment URL in its homepage or GitHub deployments, and none was configured for this QA run. The local Uvicorn service was tested with one worker, real HTTP, fresh sessions and the official out-of-order wave. No public service was created or touched.

When an authorized HTTPS service exists, run `python tests/replay.py https://YOUR-SERVICE.onrender.com --only Night_Watch_Night_0` and then the representative rush, gap, validation and isolation cases. Verify the deployed revision in Render Dashboard, `GET /health`, the 90-second readiness limit, per-event deadlines and one worker/instance. The key belongs in Render's `OPENAI_API_KEY` environment setting. A local authenticated provider run does not establish Render's provider configuration.

`render.yaml` uses `autoDeployTrigger: 'off'` and one Uvicorn worker. The free instance can sleep and local session state is lost if the process restarts. The contest packet's restrictions on commits and redeploys apply to the submitted revision. [Render Blueprint settings](https://render.com/docs/blueprint-spec) · [Render Free instance behavior](https://render.com/docs/free)

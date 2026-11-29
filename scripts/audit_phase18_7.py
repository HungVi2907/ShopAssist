"""Read-only resources and bot authentication; never persists token or chat IDs."""
import asyncio
import json
from pathlib import Path
import httpx
import audit_phase18_6 as runtime
from shopassist.bot.config import BotSettings


async def main():
    out=Path('data/interim/phase18_7/integration_results');out.mkdir(parents=True,exist_ok=True)
    runtime.OUT=out/'runtime'
    await runtime.main('audit_01.json')
    settings=BotSettings()
    result={'token_configured':bool(settings.telegram_bot_token),'existing_allowlist_configured':settings.bot_allowed_chat_ids is not None}
    async with httpx.AsyncClient(trust_env=False,timeout=15) as client:
        for method in ('getMe','getWebhookInfo'):
            try:
                response=await client.post('https://api.telegram.org/bot'+settings.telegram_bot_token+'/'+method,json={})
                data=response.json()
                if not data.get('ok'):result[method]={'ok':False,'http_status':response.status_code};continue
                value=data['result']
                result[method]={'ok':True,'username':value.get('username')} if method=='getMe' else {'ok':True,'webhook_configured':bool(value.get('url'))}
            except Exception as exc:result[method]={'ok':False,'error_type':type(exc).__name__}
    with (out/'telegram_preflight.json').open('x',encoding='utf8') as f:json.dump(result,f,indent=2)
    print(json.dumps(result))


if __name__=='__main__':asyncio.run(main())

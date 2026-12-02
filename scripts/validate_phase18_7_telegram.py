"""Supervised real polling. Operator ID stays in memory; original handlers run.

Only invoke after operator authorization for the single-chat allowlist. The
nonce identifies that chat without persisting its ID. No fabricated updates.
"""
import argparse
import asyncio
import contextvars
from datetime import datetime,timezone
import json
import logging
from pathlib import Path
import time
import uuid
import httpx
from telegram.ext import Application,TypeHandler,ApplicationHandlerStop,ExtBot
from telegram import Update
from shopassist.bot.config import BotSettings
import shopassist.bot.main as main
import shopassist.bot.handlers.messages as messages

p=argparse.ArgumentParser();p.add_argument('--nonce',required=True);p.add_argument('--out',required=True)
p.add_argument('--wait-seconds',type=float,default=0)
p.add_argument('--stage10',action='store_true',help='Capture the two-turn V2 acceptance case')
args=p.parse_args();out=Path(args.out);out.mkdir(parents=True,exist_ok=False)
operation=contextvars.ContextVar('operator_test_operation',default=None)
settings=BotSettings()
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)

TESTS=[('/start','TG01'),('/help','TG02'),('running shoes under 2000 INR','TG03'),
    ('AMCO running shoes under 2000 INR','TG04'),('Headphones under 1000 INR','TG05'),('Cheap headphones','TG06'),
    ('Shoes not exceeding 2000 rupees','TG07'),('Laptop under 500 dollars','TG08'),('Running shoes under 1 INR','TG09'),
    ('Shoes without leather','TG10'),('Wireless charging pad','TG11'),('Bluetooth speaker','TG12'),
    ('Honda City body cover','TG13'),('Tôi cần giày chạy bộ dưới 2000 rupee','TG14'),('/reset','TG15'),
    ('running shoes under 2000 INR','TG16')]
if args.stage10:
    TESTS = [
        ('Tìm đồ thể thao dưới 2.000 INR', 'V2-START'),
        ('giày nam', 'V2-ANSWER'),
    ]
completed=set()


def event(kind,**fields):
    row={'utc':datetime.now(timezone.utc).isoformat(),'monotonic':time.monotonic(),'operation':operation.get(),'kind':kind,**fields}
    with (out/'events.jsonl').open('a',encoding='utf8') as stream:
        stream.write(json.dumps(row,ensure_ascii=False)+'\n')


async def identify():
    async with httpx.AsyncClient(trust_env=False,timeout=15) as client:
        healthy=await client.get('http://127.0.0.1:8000/api/v1/health')
        if healthy.status_code!=200 or healthy.json()['status']!='healthy':raise RuntimeError('Backend is not healthy; polling not started')
        base='https://api.telegram.org/bot'+settings.telegram_bot_token+'/'
        webhook=(await client.post(base+'getWebhookInfo',json={})).json()
        if not webhook.get('ok') or webhook['result'].get('url'):raise RuntimeError('Existing webhook or unavailable Telegram; polling not started')
        until=time.monotonic()+args.wait_seconds
        pending_logged=False
        while True:
            updates=(await client.post(base+'getUpdates',json={'timeout':0,'limit':100,'allowed_updates':['message']})).json()
            if not updates.get('ok'):raise RuntimeError('Cannot inspect updates; possible other poller')
            matches=[u for u in updates['result'] if u.get('message',{}).get('text','').strip()==args.nonce and u['message']['chat']['type']=='private']
            if matches or time.monotonic()>=until:break
            if not pending_logged:
                event('waiting_for_operator',outbound_messages=0,polling_application_started=False)
                print('WAITING_FOR_OPERATOR_NONCE; no outbound messages',flush=True);pending_logged=True
            await asyncio.sleep(min(5,max(0,until-time.monotonic())))
        if len({u['message']['chat']['id'] for u in matches})!=1:
            event('operator_binding',bound=False);return None
        selected=matches[-1]
        # A long operator pause can expire only the identity cache. One explicit
        # backend preflight verifies the operational pipeline again; no retries.
        healthy=await client.get('http://127.0.0.1:8000/api/v1/health')
        if healthy.status_code!=200:
            components=healthy.json().get('components',{})
            if components.get('database')=='healthy' and components.get('ollama_routes')=='eligible_experimental' and components.get('ollama_identity')=='unverified_or_stale':
                smoke=await client.post('http://127.0.0.1:8000/api/v1/recommend',json={'query':'running shoes under 2000 INR','top_k':3,'language':'en'},
                    headers={'X-Request-ID':'p187-binding-smoke'},timeout=95)
                event('backend_preflight',http_status=smoke.status_code,business_status=smoke.json().get('status'))
                if smoke.status_code!=200 or smoke.json().get('status')!='SUCCESS':raise RuntimeError('Backend preflight did not succeed')
                healthy=await client.get('http://127.0.0.1:8000/api/v1/health')
            if healthy.status_code!=200:raise RuntimeError('Backend lost readiness; polling not started')
        event('operator_binding',bound=True,authorized_private_chats=1,private_identifiers_persisted=False)
        return selected['message']['chat']['id'],selected['update_id']


async def api_wrapper(original,*a,**kw):
    start=time.perf_counter()
    try:
        result=await original(*a,**kw)
        event('backend_result',elapsed_ms=(time.perf_counter()-start)*1000,response=result.model_dump(mode='json'))
        return result
    except BaseException as exc:event('backend_error',elapsed_ms=(time.perf_counter()-start)*1000,error_type=type(exc).__name__);raise


def instrument_application(app,chat_id,cutoff):
    async def gate(update,context):
        if update.effective_chat is None or update.effective_chat.id!=chat_id or update.effective_chat.type!='private' or update.update_id<=cutoff:
            raise ApplicationHandlerStop
    app.add_handler(TypeHandler(Update,gate),group=-2)
    for handler in app.handlers.get(0,[]):
        original=handler.callback
        async def callback(update,context,original=original):
            text=(update.effective_message.text or '').strip() if update.effective_message else ''
            repeat=next((case+'-repeat' for query,case in TESTS if query.casefold()==text.casefold()),'EXTRA')
            case=next((case for query,case in TESTS if case not in completed and query.casefold()==text.casefold()),repeat)
            completed.add(case);token=operation.set(case+'-'+uuid.uuid4().hex[:8]);start=time.perf_counter()
            event('received',case=case,private_operator=True)
            try:
                await original(update,context)
                event('handler_completed',elapsed_ms=(time.perf_counter()-start)*1000)
                if args.stage10 and case == 'V2-ANSWER' and 'V2-START' in completed:
                    app.stop_running()
            except BaseException as exc:event('handler_failed',elapsed_ms=(time.perf_counter()-start)*1000,error_type=type(exc).__name__);raise
            finally:operation.reset(token)
        handler.callback=callback
    client=app.bot_data['api_client'];recommend=client.recommend
    async def recommend_observed(*a,**kw):return await api_wrapper(recommend,*a,**kw)
    client.recommend=recommend_observed
    for name in ('send_message','send_photo','send_chat_action'):
        original=getattr(ExtBot,name)
        async def outbound(self,*a,original=original,name=name,**kw):
            start=time.perf_counter()
            if kw.get('chat_id')!=chat_id:raise RuntimeError('Outbound message outside authorized operator chat blocked')
            try:
                result=await original(self,*a,**kw)
                record={'method':name,'elapsed_ms':(time.perf_counter()-start)*1000,'server_acknowledged':True}
                # Welcome includes a personal display name; never retain its text.
                content=kw.get('text') or kw.get('caption')
                if operation.get() and not operation.get().startswith('TG01') and name!='send_chat_action' and not (content and 'Welcome to ShopAssist' in content):
                    record['content']=content
                event('telegram_ack',**record)
                return result
            except BaseException as exc:
                event('telegram_failure',method=name,elapsed_ms=(time.perf_counter()-start)*1000,error_type=type(exc).__name__)
                raise
        setattr(ExtBot,name,outbound)
    for name in ('format_recommendation_response','format_status_message','format_error_message'):
        original=getattr(messages,name)
        def format_observed(*a,original=original,name=name,**kw):
            start=time.perf_counter();result=original(*a,**kw)
            event('formatting',formatter=name,elapsed_ms=(time.perf_counter()-start)*1000)
            return result
        setattr(messages,name,format_observed)
    old_init=app.post_init
    async def ready(application):
        if old_init:await old_init(application)
        event('ready',authorized_private_chats=1,top_k=3,language='auto',api_timeout_seconds=95)
        print('OPERATOR_BOT_READY',flush=True)
    app.post_init=ready
    old_shutdown=app.post_shutdown
    async def shutdown(application):
        if old_shutdown:await old_shutdown(application)
        event('shutdown',api_client_closed=application.bot_data['api_client']._client.is_closed)
    app.post_shutdown=shutdown


def run():
    binding=asyncio.run(identify())
    if binding is None:
        print('OPERATOR_NONCE_NOT_FOUND; no polling started',flush=True);return
    chat_id,cutoff=binding
    # ID exists only in process memory/settings; it is never printed or written.
    main.get_bot_settings=lambda:BotSettings(BOT_ALLOWED_CHAT_IDS=[chat_id],BOT_DEFAULT_TOP_K=3,BOT_DEFAULT_LANGUAGE='auto',BOT_REQUEST_TIMEOUT_SECONDS=95,SHOPASSIST_API_URL='http://127.0.0.1:8000')
    create=main.create_bot_application
    def create_observed(*a,**kw):
        app=create(*a,**kw);instrument_application(app,chat_id,cutoff)
        # Keep queued messages; the cutoff gate discards historical updates safely.
        original=Application.run_polling
        def polling(self,*a,**kw):kw['drop_pending_updates']=False;return original(self,*a,**kw)
        Application.run_polling=polling
        return app
    main.create_bot_application=create_observed
    # asyncio.run closed its bootstrap loop; polling owns this fresh selector loop.
    asyncio.set_event_loop(asyncio.new_event_loop())
    main.main()


if __name__=='__main__':
    try:run()
    except Exception as exc:
        event('blocker',error_type=type(exc).__name__)
        print('SUPERVISED_BOT_BLOCKER '+type(exc).__name__,flush=True)
        raise SystemExit(1) from None

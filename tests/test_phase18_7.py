"""Offline operator restriction, presentation fidelity and failure compatibility."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
import httpx
import pytest
from pydantic import ValidationError
from telegram.ext import ApplicationHandlerStop
from telegram.error import BadRequest
from shopassist.bot.application import _restrict_private_chat
from shopassist.bot.config import BotSettings
from shopassist.bot.clients.recommendation import FastAPIRecommendationClient,BackendResponseError,BackendSchemaError
from shopassist.bot.formatters.products import format_product_card,format_status_message,text_units
from shopassist.bot.formatters.products import format_error_message
from shopassist.bot.handlers.messages import _safe_reply_html
from shopassist.bot.handlers.commands import start_command
from shopassist.api.schemas import ProductResponseItem,RecommendationResponse,ProductClaimItem

TOKEN='1234567890:TEST_NOT_A_REAL_TOKEN'


@pytest.mark.parametrize('allowed,chat,kind,permit',[
    ([123],123,'private',True),([123],456,'private',False),([],123,'private',False),
    ([123],123,'group',False),(None,123,'private',True),(None,123,'group',False),
])
def test_private_chat_gate_precedes_every_outbound_operation(allowed,chat,kind,permit):
    settings=BotSettings(_env_file=None,TELEGRAM_BOT_TOKEN=TOKEN,BOT_ALLOWED_CHAT_IDS=allowed)
    context=SimpleNamespace(bot_data={'settings':settings},bot=AsyncMock())
    update=SimpleNamespace(effective_chat=SimpleNamespace(id=chat,type=kind))
    async def run():
        if permit:await _restrict_private_chat(update,context)
        else:
            with pytest.raises(ApplicationHandlerStop):await _restrict_private_chat(update,context)
        assert not context.bot.mock_calls
    asyncio.run(run())


def test_settings_do_not_disclose_secret_inputs_or_private_allowlist():
    settings=BotSettings(_env_file=None,TELEGRAM_BOT_TOKEN=TOKEN,BOT_ALLOWED_CHAT_IDS=[123456789])
    assert TOKEN not in str(settings) and TOKEN not in repr(settings)
    assert '123456789]' not in str(settings)
    with pytest.raises(ValidationError) as exc:BotSettings(_env_file=None,TELEGRAM_BOT_TOKEN='SECRET_INVALID_TOKEN')
    assert 'SECRET_INVALID_TOKEN' not in str(exc.value)
    with pytest.raises(ValidationError):BotSettings(_env_file=None,TELEGRAM_BOT_TOKEN=TOKEN,BOT_ALLOWED_CHAT_IDS=[True])


def test_catalog_decimal_and_html_are_preserved():
    product=ProductResponseItem(product_id='p',product_name='<B & C>',category='Footwear',discounted_price=1234.95,
        summary_reason='Catalog item',product_url='https://example.test/a?x="&y=2',
        strengths=[ProductClaimItem(claim='Catalog lists: <fact>',evidence_ids=['p-E1<&'])])
    text=format_product_card(product)
    assert '1,234.95 INR' in text and '&lt;B &amp; C&gt;' in text
    assert 'href="https://example.test/a?x=&quot;&amp;y=2"' in text
    assert 'p-E1&lt;&amp;' in text


def test_operator_name_cannot_change_welcome_html():
    async def run():
        update=SimpleNamespace(effective_message=SimpleNamespace(reply_text=AsyncMock()),effective_user=SimpleNamespace(first_name='<evil>&'))
        await start_command(update,SimpleNamespace())
        text=update.effective_message.reply_text.await_args.kwargs['text']
        assert '&lt;evil&gt;&amp;' in text and '<evil>' not in text
    asyncio.run(run())


@pytest.mark.parametrize('status',['CLARIFICATION_REQUIRED','UNSUPPORTED_INTENT','VALIDATION_FAILURE','NO_RESULTS','RETRIEVAL_FAILURE','INVALID_INPUT'])
def test_business_failures_are_not_recommendation_cards(status):
    message=format_status_message(RecommendationResponse(request_id='r',status=status,overview='Safe stop'))
    assert 'Safe stop' in message and 'ShopAssist Recommendations' not in message


def test_long_unicode_card_and_bad_html_fallback_keep_plain_content():
    async def run():
        update=SimpleNamespace(effective_chat=SimpleNamespace(id=123))
        context=SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
        name='😀'*2500
        await _safe_reply_html(update,context,'<b>'+name+'</b>\n<a href="https://example.test/p">Product</a>')
        calls=context.bot.send_message.await_args_list
        assert len(calls)>1 and all(text_units(c.kwargs['text'])<=4000 for c in calls)
        assert all(c.kwargs['parse_mode'] is None for c in calls)
        assert name in ''.join(c.kwargs['text'] for c in calls)
        assert 'https://example.test/p' in ''.join(c.kwargs['text'] for c in calls)
        context.bot.send_message=AsyncMock(side_effect=[BadRequest('bad HTML'),None])
        await _safe_reply_html(update,context,'<b>Catalog &amp; facts</b>')
        assert context.bot.send_message.await_args.kwargs['text']=='Catalog & facts'
    asyncio.run(run())


@pytest.mark.parametrize('change',[
    {'discounted_price':float('nan')},{'discounted_price':-1},{'rating':float('inf')},{'currency':'USD'},
])
def test_invalid_backend_catalog_values_never_become_cards(change):
    async def run():
        product={'product_id':'p','product_name':'Shoe','category':'Footwear','discounted_price':10,'summary_reason':'Fact',**change}
        def handler(req):
            import json
            return httpx.Response(200,content=json.dumps({'request_id':'r','status':'SUCCESS','overview':'x','products':[product]}).encode())
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as raw:
            with pytest.raises(BackendSchemaError):await FastAPIRecommendationClient(client=raw).recommend('shoes')
    asyncio.run(run())


@pytest.mark.parametrize('status',[200,503])
def test_degraded_readiness_is_not_healthy(status):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(status,json={'status':'degraded','components':{},'timestamp':'now'}))) as raw:
            with pytest.raises(BackendResponseError):await FastAPIRecommendationClient(client=raw).check_health()
    asyncio.run(run())


def test_backend_error_details_do_not_leak_into_user_message_or_log(caplog):
    assert 'SECRET_INTERNAL_DETAIL' not in format_error_message(BackendResponseError(422,'SECRET_INTERNAL_DETAIL'))
    assert 'SECRET_INTERNAL_DETAIL' not in format_error_message(RuntimeError('SECRET_INTERNAL_DETAIL'))
    assert 'SECRET_INTERNAL_DETAIL' not in caplog.text


@pytest.mark.parametrize('failure', ['image','message'])
def test_delivery_failure_does_not_break_next_request_or_lease(failure):
    from shopassist.bot.handlers.messages import handle_text_message
    from shopassist.bot.session import BotSessionManager
    from telegram.error import NetworkError
    async def run():
        manager=BotSessionManager();chat=123
        settings=BotSettings(_env_file=None,TELEGRAM_BOT_TOKEN=TOKEN)
        response=RecommendationResponse(request_id='r',status='SUCCESS',overview='Catalog items',
            products=[ProductResponseItem(product_id='p',product_name='Shoe',category='Footwear',discounted_price=99,
                summary_reason='Catalog item',image='https://example.test/p.jpg')])
        client=SimpleNamespace(recommend=AsyncMock(return_value=response))
        bot=SimpleNamespace(send_chat_action=AsyncMock(),send_photo=AsyncMock(),send_message=AsyncMock())
        if failure=='image':bot.send_photo.side_effect=BadRequest('image unavailable')
        else:bot.send_message.side_effect=[NetworkError('unavailable'),None,None]
        context=SimpleNamespace(bot_data={'settings':settings,'api_client':client,'session_manager':manager},bot=bot)
        async def dispatch(message_id):
            update = SimpleNamespace(
                effective_chat=SimpleNamespace(id=chat, type="private"),
                effective_message=SimpleNamespace(text="shoes", message_id=message_id),
            )
            async with manager.ordered_chat(chat):
                await handle_text_message(update, context)

        if failure=='message':
            with pytest.raises(NetworkError):await dispatch(1)
        else:await dispatch(1)
        assert not manager.get_lock(chat).locked()
        await dispatch(2)
        assert client.recommend.await_count==2 and not manager.get_lock(chat).locked()
        if failure=='image':assert bot.send_message.await_count>=4
    asyncio.run(run())


def test_supervised_harness_accepts_operator_queries_outside_checklist(tmp_path,monkeypatch):
    import runpy
    import sys
    from unittest.mock import MagicMock
    from telegram.ext import ExtBot
    import shopassist.bot.config as config
    import shopassist.bot.handlers.messages as messages
    original_settings=config.BotSettings
    monkeypatch.setattr(config,'BotSettings',lambda:original_settings(_env_file=None,TELEGRAM_BOT_TOKEN=TOKEN))
    monkeypatch.setattr(sys,'argv',['test','--nonce','TEST','--out',str(tmp_path/'harness')])
    for name in ('send_message','send_photo','send_chat_action'):
        monkeypatch.setattr(ExtBot,name,getattr(ExtBot,name))
    for name in ('format_recommendation_response','format_status_message','format_error_message'):
        monkeypatch.setattr(messages,name,getattr(messages,name))
    code=runpy.run_path('scripts/validate_phase18_7_telegram.py',run_name='harness_offline_test')
    original=AsyncMock()
    handler=SimpleNamespace(callback=original)
    app=SimpleNamespace(handlers={0:[handler]},add_handler=MagicMock(),post_init=None,post_shutdown=None,
        bot_data={'api_client':SimpleNamespace(recommend=AsyncMock())})
    code['instrument_application'](app,123,10)
    gate=app.add_handler.call_args.args[0].callback
    update=SimpleNamespace(update_id=11,effective_chat=SimpleNamespace(id=123,type='private'),
        effective_message=SimpleNamespace(text='A new operator shopping request, not an exact checklist string'))
    async def run():
        await gate(update,None);await handler.callback(update,None)
        original.assert_awaited_once()
        update.effective_chat.id=456
        with pytest.raises(ApplicationHandlerStop):await gate(update,None)
        update.effective_chat.id=123;update.update_id=10
        with pytest.raises(ApplicationHandlerStop):await gate(update,None)
    asyncio.run(run())

from api.price_sync_policy import configure_tradingview_client, retryable_price_failure, sync_with_retries


def test_timeout_with_fallback_404_can_recover():
    outcomes = iter([(False, 'TradingView error: Connection timed out (Yahoo fallback: 404 Not Found)'),
                     (True, 'saved dated candles')])
    calls, sleeps = [], []
    def fetch(symbol, **kwargs):
        calls.append((symbol, kwargs))
        return next(outcomes)
    assert sync_with_retries(fetch, 'APPC.EGX', max_retries=2, retry_delay=1,
                            sleep=sleeps.append, jitter=lambda a, b: 0,
                            refresh_latest=True) == (True, 'saved dated candles')
    assert len(calls) == 2 and calls[0][1]['refresh_latest'] is True
    assert sleeps == [2]


def test_no_trade_response_is_not_retried():
    calls, sleeps = [], []
    def fetch(*args, **kwargs):
        calls.append(1)
        return False, 'TradingView error: No current EGX session bar returned for APPC'
    ok, reason = sync_with_retries(fetch, 'APPC', max_retries=999, retry_delay=999, sleep=sleeps.append)
    assert not ok and 'No current EGX session bar' in reason
    assert len(calls) == 1 and sleeps == []
    assert not retryable_price_failure('No data found for APPC')


def test_deadline_failure_retries_bounded_with_backoff_then_succeeds():
    outcomes = iter([(False, 'TimeoutError: TradingView total request deadline exceeded'),
                     (False, 'TimeoutError: TradingView total request deadline exceeded'),
                     (True, 'saved dated candles')])
    calls, sleeps = [], []
    def fetch(*args, **kwargs):
        calls.append(1)
        return next(outcomes)
    ok, _ = sync_with_retries(fetch, 'AIH', max_retries=999, retry_delay=2,
                              sleep=sleeps.append, jitter=lambda a, b: 0)
    assert ok and len(calls) == 3 and sleeps == [4, 8]
    assert retryable_price_failure('TradingView total request deadline exceeded')


def test_transient_failure_exhausts_at_three_attempts():
    calls, sleeps = [], []
    def fetch(*args, **kwargs):
        calls.append(1)
        return False, 'HTTP 503 from provider'
    ok, reason = sync_with_retries(fetch, 'AIH', max_retries=999, retry_delay=999,
                                   sleep=sleeps.append, jitter=lambda a, b: 0)
    assert not ok and '3 attempts' in reason
    assert len(calls) == 3 and sleeps == [30, 30]


def test_terminal_failure_does_not_retry():
    calls = []
    def fetch(*args, **kwargs):
        calls.append(1)
        return False, 'Symbol not found on EGX'
    assert not sync_with_retries(fetch, 'INVALID', max_retries=3, retry_delay=1,
                                sleep=lambda _: (_ for _ in ()).throw(AssertionError('must not sleep')))[0]
    assert len(calls) == 1


def test_socket_timeout_is_clamped(monkeypatch):
    class Client:
        _TvDatafeed__ws_timeout = 5
    monkeypatch.setenv('TRADINGVIEW_SOCKET_TIMEOUT', '999')
    assert configure_tradingview_client(Client())._TvDatafeed__ws_timeout == 30
    monkeypatch.setenv('TRADINGVIEW_SOCKET_TIMEOUT', 'invalid')
    assert configure_tradingview_client(Client())._TvDatafeed__ws_timeout == 15


def test_primary_error_controls_retry():
    assert retryable_price_failure('Connection timed out (Yahoo fallback: symbol not found)')
    assert not retryable_price_failure('Invalid exchange: INVALID')

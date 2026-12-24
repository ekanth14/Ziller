"""Cumulative, restart-safe Spot lifecycle. All exchange access is supplied by ExecutionBot."""
from contextlib import closing
import hashlib
import json
import logging
import math
import threading
import time
import uuid

from cryptoscope.storage.sqlite import connect_database
from cryptoscope.execution.accounting import SymbolRules,fill_summary

logger=logging.getLogger(__name__)
TERMINAL={'FILLED','CANCELED','EXPIRED','EXPIRED_IN_MATCH','REJECTED'}
# Signals, stops and targets come from real prices; testnet orders fill at testnet prices, which can be 10 % away.
MAX_GAP_OF_STOP=0.5   # largest accepted price difference, as a share of the trade's own stop distance
ORDER_NOT_FOUND=-2013      # Binance: "Order does not exist."
MISSING_ORDER_AGE_S=60.0   # a younger order may still be on its way, so "does not exist" proves nothing yet


class TestnetLifecycle:
    def coin_lock(self,symbol):
        """Held by whoever buys, sells, checks or repairs this coin at the exchange. Orders run on the event loop, the exchange
        check of every minute in a thread of its own: without the lock the check takes a half-finished order for an error and
        halts the fleet. Never `await` while holding it."""
        return self._coin_locks.setdefault(symbol,threading.RLock())

    def _rules(self,symbol):
        return SymbolRules(self.binance_client.get_symbol_info(symbol))

    def _observation(self,reference,order,rules):
        if not isinstance(order,dict):raise ValueError('Invalid exchange observation')
        # Retain the received cumulative amounts even if fee evidence is not
        # yet available. No account response or credentials enter this ledger.
        body={k:order.get(k) for k in ('orderId','status','executedQty','cummulativeQuoteQty')}
        previous=self._read_observation(reference) or {}
        if float(body.get('executedQty') or 0)<float(previous.get('executedQty') or 0):raise ValueError('Cumulative fill moved backwards')
        body['summary']=None
        self._write_observation(reference,rules.symbol,body)
        trades=None
        if float(order.get('executedQty',0)) and not order.get('fills'):
            trades=self.binance_client.get_my_trades(rules.symbol,order.get('orderId'))
        summary=fill_summary(order,rules.base,rules.quote,trades)
        body['summary']=summary;self._write_observation(reference,rules.symbol,body)
        return summary

    def _write_observation(self,reference,symbol,body):
        with closing(connect_database(self.db_path)) as db:
            previous=db.execute('SELECT payload FROM exchange_observations WHERE reference=?',(str(reference),)).fetchone()
            if previous:body={**json.loads(previous[0]),**body}
            db.execute('INSERT INTO exchange_observations VALUES (?,?,?,?) ON CONFLICT(reference) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at',
                (str(reference),symbol,json.dumps(body,allow_nan=False),time.time()));db.commit()

    def _read_observation(self,reference):
        with closing(connect_database(self.db_path,readonly=True)) as db:
            row=db.execute('SELECT payload FROM exchange_observations WHERE reference=?',(str(reference),)).fetchone()
        return json.loads(row[0]) if row else None

    def _set_order_status(self,reference,status):
        with closing(connect_database(self.db_path)) as db:
            db.execute('UPDATE orders SET status=? WHERE order_id=?',(status,reference));db.commit()

    def _order_status(self,reference):
        with closing(connect_database(self.db_path,readonly=True)) as db:
            row=db.execute('SELECT status FROM orders WHERE order_id=?',(reference,)).fetchone()
        return row[0] if row else None

    def _settle_working_order(self,symbol,order):
        if order.get('status') not in TERMINAL:
            # Only the exact order created by this bot is canceled. A partial
            # cancellation response is then accounted at its cumulative fill.
            try:return self.binance_client.cancel_order(symbol,order_id=order['orderId'])
            except Exception:
                self.halt_state.halt('Own order cancellation unresolved',self.name)
        return order

    def testnet_gap_reason(self,intent):
        """Why this coin's testnet price does not fit the trade, or None. No usable price counts as not fitting."""
        try:
            quote=self.binance_client.get_quote(intent.symbol)
            gaps=[float(quote[k])/intent.entry_price-1 for k in ('last','bid','ask')]
            limit=MAX_GAP_OF_STOP*abs(intent.entry_price-intent.stop_loss)/intent.entry_price
        except Exception as exc:
            return f'TESTNET_PRICE_GAP: no testnet price for {intent.symbol} ({type(exc).__name__})'
        if all(abs(g)<=limit for g in gaps):return None      # a NaN price never passes
        worst=next((g for g in gaps if not math.isfinite(g)),max(gaps,key=abs))
        return (f'TESTNET_PRICE_GAP: {intent.symbol} on testnet is {abs(worst)*100:.2f}% '
                f'{"below" if worst<0 else "above"} the real price (limit {limit*100:.2f}%, half the stop distance)')

    def testnet_size_reason(self,intent,approved_quantity):
        """Why this order is too small once rounded to the exchange's steps, or None. It has to be large enough to buy and
        still at its stop, or the stop order is refused. Any other problem is left to the entry, which halts for a review."""
        try:rules=self._rules(intent.symbol)
        except Exception:return None
        try:rules.quantity(rules.quantity(approved_quantity,intent.entry_price),intent.stop_loss)
        except ValueError:
            return (f'TOO_SMALL_TO_PROTECT: {float(approved_quantity)*intent.entry_price:.2f} USDT of {intent.symbol}, rounded down to '
                    f'steps of {rules.market_step}, would be outside the exchange limits when bought or at its stop')
        return None

    def _testnet_entry(self,intent,approved_quantity):
        symbol=intent.symbol;rules=self._rules(symbol)
        if intent.direction!='BUY' or symbol in self.active_positions:raise ValueError('Spot entry conflicts with known exposure')
        if (not all(math.isfinite(float(value)) for value in
                    (approved_quantity,intent.entry_price,intent.stop_loss,intent.take_profit))
            or not (0<intent.stop_loss<intent.entry_price<intent.take_profit)):
            raise ValueError('Invalid approved Spot entry bracket')
        qty=rules.quantity(approved_quantity,intent.entry_price)
        reference_hash=hashlib.sha256(intent.intent_id.encode()).hexdigest()[:24]
        reference='entry_'+reference_hash
        if not self._record_uncertain_order(intent.intent_id,symbol,'BUY',reference,qty):raise ValueError('Entry reference already exists')
        # Bracket survives a lost network response and process restart.
        self._write_observation(reference,symbol,dict(bracket=dict(stop=intent.stop_loss,target=intent.take_profit),requested_quantity=qty))
        order=self.binance_client.create_order(symbol=symbol,side='BUY',order_type='MARKET',quantity=qty,client_order_id=reference)
        order=self._settle_working_order(symbol,order)
        return self._adopt_entry(reference,intent.intent_id,symbol,order,rules,intent.stop_loss,intent.take_profit)

    def _adopt_entry(self,reference,intent_id,symbol,order,rules,stop,target):
        if (not str(order.get('orderId','')).isdigit() or order.get('symbol',symbol)!=symbol
            or order.get('side','BUY')!='BUY'):
            raise ValueError('Entry exchange identity conflicts with owned order')
        summary=self._observation(reference,order,rules)
        net=summary['gross']-summary['base_fee']
        if net<=0:raise ValueError('No confirmed net inventory')
        cost=summary['quote']+summary['quote_fee']
        pos=dict(symbol=symbol,side='BUY',quantity=net,entry_price=cost/net,stop_price=stop,target_price=target,
            stop_order_id=None,created_at=time.time(),mode='TESTNET',entry_reference=reference,
            entry_quantity=net,entry_cost_usd=cost,exit_references=[],base_asset=rules.base,quote_asset=rules.quote,
            commission_by_asset=summary['fees'],entry_commissions=summary['fees'],fee_valuation_complete=summary['valuation_complete'])
        self.active_positions[symbol]=pos;self._save_position_db(pos)
        terminal=order.get('status') in TERMINAL
        self._set_order_status(reference,order.get('status') if terminal else 'RECONCILE_REQUIRED')
        if order.get('status')!='FILLED' or not summary['valuation_complete']:
            self.halt_state.halt('Partial entry or unvalued commission retained',self.name)
        stop_reference='stop_'+reference.removeprefix('entry_')
        pos['stop_client_id']=stop_reference
        self._save_position_db(pos)
        try:
            protected=rules.quantity(net,stop)
            pos['protected_quantity']=protected
            self._record_uncertain_order(intent_id,symbol,'SELL',stop_reference,protected,order_type='STOP_LOSS')
            try:
                protection=self.binance_client.create_order(symbol=symbol,side='SELL',order_type='STOP_LOSS',quantity=protected,stop_price=rules.price(stop),client_order_id=stop_reference)
            except Exception:
                protection=self.binance_client.get_order(symbol=symbol,client_order_id=stop_reference)
            if not str(protection.get('orderId','')).isdigit():raise ValueError('Protection identity unavailable')
            pos['stop_order_id']=str(protection['orderId'])
            if (protection.get('status')!='NEW' or protection.get('symbol',symbol)!=symbol
                or protection.get('side','SELL')!='SELL' or protection.get('type','STOP_LOSS')!='STOP_LOSS'
                or ('origQty' in protection and abs(float(protection['origQty'])-protected)>1e-10)):
                raise ValueError('Protection not confirmed resting')
            self._set_order_status(stop_reference,'NEW')
            if abs(protected-net)>1e-10:self.halt_state.halt('Untradable base residual retained',self.name)
        except Exception:self.halt_state.halt('Exchange protection unavailable; exposure retained',self.name)
        self._save_position_db(pos)
        return pos

    def reconcile_uncertain_entries(self,cancel_working=False):
        """Read/reconcile owned entry IDs; never create a replacement entry."""
        with closing(connect_database(self.db_path,readonly=True)) as db:
            pending=db.execute("SELECT order_id,intent_id,symbol FROM orders WHERE status='RECONCILE_REQUIRED' AND order_id LIKE 'entry_%'").fetchall()
        for reference,intent_id,symbol in pending:
            with self.coin_lock(symbol):
                if self._order_status(reference)!='RECONCILE_REQUIRED':continue      # that buy has finished meanwhile
                try:
                    prior=self._read_observation(reference) or {}
                    order=self.binance_client.get_order(symbol=symbol,client_order_id=reference)
                    if cancel_working and order.get('status') not in TERMINAL:
                        order=self._settle_working_order(symbol,order)
                    if float(order.get('executedQty',0))==0 and order.get('status') in TERMINAL:
                        self._set_order_status(reference,order['status']);continue
                    bracket=prior.get('bracket')
                    if not bracket:raise ValueError('Entry bracket unavailable')
                    # Reconstructing inventory is read-only with respect to the
                    # exchange. Protection placement needs an explicit repair call.
                    summary=self._observation(reference,order,self._rules(symbol))
                    net=summary['gross']-summary['base_fee'];cost=summary['quote']+summary['quote_fee']
                    if net<=0:raise ValueError('No net inventory')
                    if symbol in self.active_positions:
                        pos=self.active_positions[symbol]
                        if pos.get('entry_reference')!=reference:raise ValueError('Conflicting recovered entry')
                        consumed=0.
                        for ref in pos.get('exit_references',[]):
                            prior_exit=(self._read_observation(ref) or {}).get('summary')
                            if prior_exit is None:raise ValueError('Recovered close evidence incomplete')
                            consumed+=prior_exit['gross']+prior_exit['base_fee']
                        if consumed>net+1e-9:raise ValueError('Recovered inventory conflict')
                        pos.update(quantity=max(0.,net-consumed),entry_price=cost/net,entry_cost_usd=cost,entry_quantity=net,
                            entry_commissions=summary['fees'],commission_by_asset=summary['fees'],fee_valuation_complete=summary['valuation_complete'])
                        self._save_position_db(pos)
                        if order.get('status') in TERMINAL:self._set_order_status(reference,order['status'])
                        self.halt_state.halt('Recovered cumulative entry requires protection review',self.name)
                        continue
                    pos=dict(symbol=symbol,side='BUY',quantity=net,entry_price=cost/net,entry_cost_usd=cost,entry_quantity=net,
                        entry_reference=reference,exit_references=[],stop_price=bracket['stop'],target_price=bracket['target'],
                        stop_order_id=None,created_at=time.time(),mode='TESTNET',commission_by_asset=summary['fees'],fee_valuation_complete=summary['valuation_complete'])
                    self.active_positions[symbol]=pos;self._save_position_db(pos)
                    if order.get('status') in TERMINAL:self._set_order_status(reference,order['status'])
                    self.halt_state.halt('Recovered exchange inventory requires protection repair',self.name)
                except Exception:self.halt_state.halt('Owned entry reconciliation incomplete',self.name)

    def settle_leftover_exits(self,pending):
        """Settle stop/close records that outlived their position; return the rows that still need reconciliation.

        Runs at start, before the halt decision. Reads the exchange only: no order is sent or cancelled, and a halt
        that is already set stays set. A symbol with an open position or an unresolved entry is never touched.
        """
        exposed=set(self.active_positions)|{row['symbol'] for row in pending if not self._is_exit(row)}
        remaining=[]
        for row in pending:
            status=None
            if self._is_exit(row) and row['mode']=='TESTNET' and row['symbol'] not in exposed:
                try:status=self._leftover_exit_status(row)
                except Exception as exc:
                    logger.warning('[%s] Leftover order %s for %s not confirmed (%s)',self.name,row['order_id'],row['symbol'],type(exc).__name__)
            if status is None:remaining.append(row);continue
            self._set_order_status(row['order_id'],status)
            logger.info('[%s] Leftover order %s for %s settled as %s: no open position',self.name,row['order_id'],row['symbol'],status)
        return remaining

    @staticmethod
    def _is_exit(row):
        return row['side']=='SELL' and str(row['order_id']).startswith(('stop_','close_'))

    def _leftover_exit_status(self,row):
        """The order's final status when the exchange proves it can no longer change what we own, else None."""
        reference,symbol=row['order_id'],row['symbol']
        try:order=self.binance_client.get_order(symbol=symbol,client_order_id=reference)
        except Exception as exc:     # the client's errors carry Binance's code; this module may not import the client
            if getattr(exc,'code',None)==ORDER_NOT_FOUND and time.time()-float(row['created_at'])>=MISSING_ORDER_AGE_S:return 'REJECTED'
            raise
        if (order.get('symbol')!=symbol or order.get('side')!='SELL' or order.get('clientOrderId')!=reference
                or order.get('status') not in TERMINAL):return None
        executed=float(order['executedQty'])
        if executed==0:return None if order['status']=='FILLED' else order['status']
        # It sold something: settled only if exactly that amount is already in the books.
        for key in (reference,str(order.get('orderId'))):
            booked=self._read_observation(key) or {}
            if booked.get('summary') and abs(float(booked['summary']['gross'])-executed)<=1e-9:return order['status']
        return None

    def _confirmed_testnet_close(self,symbol,pos):
        try:
            if pos.get('mode')!='TESTNET':raise ValueError('Unverified position provenance')
            rules=self._rules(symbol)
            initial=pos.setdefault('entry_quantity',pos['quantity'])
            pos.setdefault('entry_cost_usd',initial*pos['entry_price'])
            references=pos.setdefault('exit_references',[])
            stop_id=pos.get('stop_order_id')
            if stop_id and str(stop_id).isdigit() and str(stop_id) not in references:
                order=self.binance_client.get_order(symbol=symbol,order_id=int(stop_id))
                order=self._settle_working_order(symbol,order)
                self._observation(str(stop_id),order,rules)
                if order.get('status') not in TERMINAL:raise ValueError('Protective cancellation unresolved')
                own_stop_ref=pos.get('stop_client_id') or (
                    'stop_'+pos['entry_reference'].removeprefix('entry_') if pos.get('entry_reference') else None)
                if own_stop_ref:self._set_order_status(own_stop_ref,order['status'])
                references.append(str(stop_id));pos['stop_order_id']=None
            previous=pos.get('exit_client_id')
            if previous and previous not in references:references.append(previous)
            # Refresh incomplete owned closes; a lost response never means retry.
            for ref in references:
                observed=self._read_observation(ref)
                if not observed or observed.get('status') not in TERMINAL:
                    order=self.binance_client.get_order(symbol=symbol,client_order_id=ref)
                    order=self._settle_working_order(symbol,order)
                    self._observation(ref,order,rules)
            def totals():
                consumed=proceeds=0.;complete=True;pending=False
                fees=dict(pos.get('entry_commissions',{}))
                for ref in references:
                    observed=self._read_observation(ref);s=observed.get('summary') if observed else None
                    if not s:raise ValueError('Close fee evidence incomplete')
                    consumed+=s['gross']+s['base_fee'];proceeds+=s['quote']-s['quote_fee']
                    complete=complete and s['valuation_complete'];pending=pending or observed['status'] not in TERMINAL
                    for asset,amount in s['fees'].items():fees[asset]=fees.get(asset,0.)+amount
                pos['commission_by_asset']=fees
                return consumed,proceeds,complete,pending
            consumed,proceeds,valued,pending=totals()
            remaining=initial-consumed
            if remaining < -1e-9:raise ValueError('Exchange close exceeds owned inventory')
            pos['quantity']=max(0.,remaining);self._save_position_db(pos)
            if remaining>1e-10 and not pending:
                qty=rules.quantity(remaining,pos['entry_price'])
                reference='close_'+uuid.uuid4().hex[:24]
                pos['exit_client_id']=reference;references.append(reference)
                self._record_uncertain_order(reference,symbol,'SELL',reference,qty)
                self._save_position_db(pos)
                order=self.binance_client.create_order(symbol=symbol,side='SELL',order_type='MARKET',quantity=qty,client_order_id=reference)
                order=self._settle_working_order(symbol,order)
                self._observation(reference,order,rules)
                self._set_order_status(reference,order['status'] if order.get('status') in TERMINAL else 'RECONCILE_REQUIRED')
                consumed,proceeds,valued,pending=totals();remaining=initial-consumed
                if remaining < -1e-9:raise ValueError('Exchange close exceeds owned inventory')
                pos['quantity']=max(0.,remaining);self._save_position_db(pos)
            if pending or remaining>1e-10:
                raise ValueError('Residual exposure retained for reconciliation')
            pos['closed_quantity']=initial
            pos['fee_valuation_complete']=bool(valued and pos.get('fee_valuation_complete',True))
            pos['closed']=True
            self._save_position_db(pos)
            if not valued or not pos.get('fee_valuation_complete',True):
                self.halt_state.halt('Unvalued commission retained in audit ledger',self.name)
                return None
            return proceeds/initial
        except Exception:
            self._save_position_db(pos)
            self.halt_state.halt('Exchange close unresolved; exposure retained',self.name)
            return None

    # ------------------------------------------------------------------
    # Exchange-side stop handling (used by periodic reconciliation)
    # ------------------------------------------------------------------
    def book_filled_stop(self,symbol,pos,order):
        """Account for an exchange stop that filled while the bot was not watching.

        Validates the order identity, then reuses the cumulative close accounting so fills,
        fees and residuals are booked exactly like a bot-initiated close. Returns the average
        exit price, or None if accounting could not be completed (the position is then retained
        and the latch halted by the close routine).
        """
        if (pos.get('mode')!='TESTNET' or str(order.get('orderId'))!=str(pos.get('stop_order_id'))
                or order.get('symbol',symbol)!=symbol or order.get('side')!='SELL'
                or order.get('type') not in {'STOP_LOSS','STOP_LOSS_LIMIT'} or order.get('status')!='FILLED'):
            raise ValueError('Stop fill identity does not match the owned protective order')
        return self._confirmed_testnet_close(symbol,pos)

    def repair_protection(self,symbol,pos):
        """Restore exchange protection for an owned, unprotected position.

        Returns ('ADOPTED'|'PLACED',None) or ('CLOSED',exit_price). Never creates new exposure:
        - an existing resting owned stop is adopted instead of duplicated;
        - if price is already through the stop level the position is closed at market;
        - otherwise a fresh STOP_LOSS is placed with a new client id and read back.
        Rate-limited to 3 attempts per 10 minutes per position. Raises on any failure.
        """
        if pos.get('mode')!='TESTNET' or float(pos.get('quantity',0))<=0:raise ValueError('Nothing to protect')
        now=time.time()
        attempts=[t for t in pos.get('repair_attempts',[]) if now-t<600]
        if len(attempts)>=3:raise ValueError('Protection repair rate limit reached')
        attempts.append(now);pos['repair_attempts']=attempts
        stop=float(pos['stop_price'])
        for open_order in self.binance_client.get_open_orders(symbol):
            if (open_order.get('side')=='SELL' and open_order.get('type') in {'STOP_LOSS','STOP_LOSS_LIMIT'}
                    and str(open_order.get('clientOrderId','')).startswith('stop_')):
                pos['stop_order_id']=str(open_order['orderId']);pos['stop_client_id']=open_order.get('clientOrderId')
                pos['protected_quantity']=float(open_order.get('origQty',pos['quantity']))
                self._save_position_db(pos);return 'ADOPTED',None
        if float(self.binance_client.get_ticker_price(symbol))<=stop:
            actual=self._confirmed_testnet_close(symbol,pos)
            if actual is None:raise ValueError('Close through the stop level unresolved')
            return 'CLOSED',actual
        rules=self._rules(symbol)
        protected=rules.quantity(pos['quantity'],stop)
        seed=f"{pos.get('entry_reference','')}|{len(attempts)}|{int(now)}"
        reference='stop_rep_'+hashlib.sha256(seed.encode()).hexdigest()[:16]
        self._record_uncertain_order(reference,symbol,'SELL',reference,protected,order_type='STOP_LOSS')
        self._save_position_db(pos)
        try:
            protection=self.binance_client.create_order(symbol=symbol,side='SELL',order_type='STOP_LOSS',quantity=protected,stop_price=rules.price(stop),client_order_id=reference)
        except Exception:
            protection=self.binance_client.get_order(symbol=symbol,client_order_id=reference)
        if (not str(protection.get('orderId','')).isdigit() or protection.get('status')!='NEW'
                or protection.get('symbol',symbol)!=symbol or protection.get('side','SELL')!='SELL'):
            raise ValueError('Replacement protection not confirmed resting')
        pos['stop_order_id']=str(protection['orderId']);pos['stop_client_id']=reference;pos['protected_quantity']=protected
        self._set_order_status(reference,'NEW');self._save_position_db(pos)
        return 'PLACED',None

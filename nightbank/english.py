import json
import re
from typing import Any

from .facts import CARD, CUSTOMER, FEATURES, UNKNOWN
from .rules import CompileError

OUT = 'outgoing payments (transfers, mfs cash-outs, card payments or bill payments)'
INCLUDE = ', including this event if it qualifies'
FAILED_LOGIN_WINDOWS = {
    spec.minutes: key for key, spec in FEATURES.items()
    if spec.key == CUSTOMER and spec.op == 'count' and spec.condition == 'failed' and spec.minutes is not None
}
CARD_HISTORY_WINDOWS = {
    (spec.op, spec.minutes, spec.current): key for key, spec in FEATURES.items()
    if spec.key == CARD and spec.op in {'count', 'max'} and not spec.condition
}
ALIAS = {
    'the amount': 'event.amount', 'the memo': 'event.memo',
    'whether the payee is new': 'counterparty.is_new',
    'the hour on the dhaka clock': 'txn.hour',
    'the hour of this event on the dhaka clock': 'txn.hour',
    'the hour on the dhaka clock when the event happened': 'txn.hour',
    'the available balance of this account immediately before the event': 'account.balance',
    "whether the event location is exactly the customer's home location": 'txn.geo_is_home',
    "the amount as a whole-number percentage of the customer's average monthly outgoing amount": 'txn.amount_pct_of_monthly_avg',
    'whether this is a transfer to a payee the customer has never paid before': 'counterparty.is_new',
    'the number of dhaka calendar days since this customer first paid the transfer payee': 'counterparty.first_seen_days',
    "whether this transfer's payee was confirmed as a fraudster by the analysts": 'counterparty.confirmed_fraud',
    'the full minutes since this customer last added this payee as a beneficiary': 'counterparty.mins_since_beneficiary_add',
    "the customer's risk score": UNKNOWN,
    'the number of distinct agents for mfs cash-outs from the same account in the 90 minutes before this event' + INCLUDE: 'f.agents_90m',
    'the number of earlier bill payments from the same account in the 20 minutes before this event': 'f.bills_20m',
    'the largest card payment amount on the same card in the 120 minutes before this event' + INCLUDE: 'f.card_max_120m',
    'the largest earlier card payment amount on the same card in the 30 minutes before this event': 'f.card_max_30m',
    'the number of earlier mfs cash-outs by this customer in the 60 minutes before this event': 'f.cash_count_60m',
    'the largest earlier mfs cash-out amount from the same account in the 45 minutes before this event': 'f.cash_max_45m',
    'the number of earlier mfs cash-outs from the same account in the 10 minutes before this event': 'f.cashouts_10m',
    'the sum of amounts of earlier transfers or logins by this customer in the 60 minutes before this event, skipping events without an amount': 'f.cust_amt_60m',
    'the number of earlier transfers or mfs cash-outs on the same device with an amount of 10000 taka or more in the 60 minutes before this event': 'f.dev_big_60m',
    'the number of earlier failed logins on the same device in the 30 minutes before this event': 'f.dev_fail_30m',
    'the number of distinct customers with earlier logins or transfers on the same device in the 60 minutes before this event': 'f.dev_people_60m',
    'the number of distinct devices used for earlier logins by this customer in the 60 minutes before this event': 'f.devices_60m',
    'the memo of the latest earlier transfer from the same account': 'f.last_memo',
    'the memo of the latest earlier transfer or mfs cash-out from the same account': 'f.last_out_memo',
    "the method of this customer's latest password reset": 'f.last_reset_method',
    'the method of the latest earlier password reset of this customer': 'f.last_reset_method',
    "the full minutes since this customer's latest device change": 'f.mins_since_device_change',
    "the full minutes since this customer's latest failed login": 'f.mins_since_fail',
    "the full minutes since this customer's latest successful login": 'f.mins_since_login',
    f'the full minutes since the latest of the {OUT} from the same account': 'f.mins_since_out',
    "the full minutes since this customer's latest password reset": 'f.mins_since_reset',
    "the full minutes since this customer's latest sim swap": 'f.mins_since_sim_swap',
    'the whole minutes since the most recent sim swap of this customer': 'f.mins_since_sim_swap',
    "the new device of this customer's latest device change": 'f.new_device',
    'the sum of amounts of earlier transfers from the same account to payees the customer had never paid before, in the 90 minutes before this event': 'f.out_new_sum_90m',
    f'the sum of amounts of {OUT} from the same account in the 30 minutes before this event' + INCLUDE: 'f.out_sum_30m_inc',
    'the number of distinct sending accounts for earlier transfers to this payee account in the 60 minutes before this event': 'f.payers_60m',
    'the number of earlier card payments on the same card with an amount of 100 taka or less in the 10 minutes before this event': 'f.small_card_10m',
    'the largest earlier transfer amount from the same account in the 60 minutes before this event': 'f.tr_max_60m',
}
WORDINGS = {
    'event.type': ('the event type', 'the type of this event', 'the kind of event'),
    'event.amount': ('the amount', 'the amount of this payment', 'the transaction amount'),
    'event.account_id': ('the source account identifier', 'the account the payment is from', 'the sending account ID'),
    'event.customer.id': ('the customer identifier', "the customer's ID", 'the ID of this customer'),
    'event.customer.segment': ('the customer segment', "the customer's segment", 'the segment of this customer'),
    'event.customer.age_band': ('the customer age band', "the customer's age band", "this customer's age band",
                                'the customer age group', 'the age group of this customer', 'age band'),
    'event.customer.account_age_days': ('the account age in days', 'the number of days since the account was opened', "the customer's account age in days"),
    'event.customer.last_active_days': ('the days since the customer last used the account before tonight', "the customer's days since last activity", 'the number of days of inactivity before this night'),
    'event.customer.avg_monthly_out': ('the average monthly outgoing amount', "the customer's average monthly outgoing amount", "the customer's average monthly spend"),
    'event.customer.home_geo': ("the customer's home location", 'the customer home city or district', "the customer's usual city or district"),
    'event.geo': ('the event location', 'the city or district of this event', 'the location of the payment'),
    'event.device_id': ('the device identifier', 'the device used for this event', 'the ID of the device used'),
    'event.rail': ('the transfer rail', 'the rail of the transfer', 'the payment rail used'),
    'event.memo': ('the memo', 'the payment memo', 'the note written by the customer'),
    'event.counterparty.account_id': ("the payee's account identifier", "the payee's account ID",
                                      'the payee account', 'the payee account identifier', 'the payee account id',
                                      'the receiving account identifier'),
    'event.counterparty.bank': ("the payee's bank", 'the payee bank', "the payee's bank name",
                                'the bank of the payee', 'the bank of this payee', 'the receiving bank'),
    'event.counterparty.name': ("the payee's name", 'the payee name', 'the name of the payee',
                                'the name of this payee', 'the name of the receiving party'),
    'event.counterparty.first_seen': ('the date this customer first paid this payee', 'the first payment date for this payee', 'the date the payee was first paid by this customer'),
    'event.agent_id': ('the cash-out agent identifier', 'the ID of the MFS agent', 'the agent used for this cash-out'),
    'event.card_id': ('the card identifier', 'the ID of the card used', 'the payment card identifier'),
    'event.merchant.id': ('the merchant identifier', 'the ID of the merchant', 'the card-payment merchant identifier'),
    'event.merchant.category': ("the merchant's category", 'the category of the merchant', 'what the card-payment merchant sells'),
    'event.merchant.country': ("the merchant's country", 'the country of the merchant', 'the card-payment merchant country'),
    'event.entry_mode': ('the card payment entry mode', 'the way the card was used', 'the card entry mode'),
    'event.biller_category': ('the bill category', 'the category of the biller', 'the kind of bill being paid'),
    'event.source': ('the source of the salary', 'who paid this salary', 'the salary payer'),
    'event.source_country': ('the remittance source country', 'where the remittance came from', 'the country that sent the remittance'),
    'event.success': ('whether the login succeeded', 'whether this login was successful', 'the login success flag'),
    'event.old_device_id': ('the old device identifier', 'the device before the change', 'the ID of the previous device'),
    'event.new_device_id': ('the new device identifier in this change', 'the device after this change', 'the new device of this event'),
    'event.method': ('the password reset method', 'how the password was reset', 'the method used to reset the password'),
    'event.beneficiary.account_id': ("the beneficiary's account identifier", 'the ID of the account saved as a beneficiary', 'the saved beneficiary account identifier'),
    'event.beneficiary.bank': ("the beneficiary's bank", 'the bank of the saved beneficiary', 'the bank of the beneficiary being added'),
    'event.beneficiary.name': ("the beneficiary's name", 'the name of the saved beneficiary', 'the name of the beneficiary being added'),
    'event.ref_seq': ('the sequence number the verdict refers to', 'the sequence of the event reviewed by the analyst', 'the sequence number referenced by the verdict'),
    'event.verdict': ("the analyst's verdict", 'the verdict on the referenced event', 'the verdict of this review'),
}
ALIAS.update({phrase.lower(): name for name, phrases in WORDINGS.items() for phrase in phrases})
for name, minutes in (('f.cp_senders_30m', 30), ('f.senders_15m', 15), ('f.senders_to_cp_60m', 60)):
    ALIAS[f'the number of distinct sending accounts for transfers to this payee account in the {minutes} minutes before this event' + INCLUDE] = name
for name, minutes in (('f.card_30m', 30), ('f.card_cnt_5m', 5), ('f.card_count_10m', 10), ('f.card_txn_15m', 15)):
    ALIAS[f'the number of earlier card payments on the same card in the {minutes} minutes before this event'] = name
for minutes, key in FAILED_LOGIN_WINDOWS.items():
    for qualifier in ('', 'earlier '):
        ALIAS[f'the number of {qualifier}failed logins by this customer in the {minutes} minutes before this event'] = key
for minutes in (10, 15, 20, 25, 30, 60):
    ALIAS[f'the number of {OUT} from the same account in the {minutes} minutes before this event'] = (
        'f.out_cnt_60m' if minutes == 60 else f'f.out_count_{minutes}m')
for minutes in (15, 30, 60, 90):
    ALIAS[f'the sum of amounts of {OUT} from the same account in the {minutes} minutes before this event'] = f'f.out_sum_{minutes}m'

HISTORY_WINDOW = r'in the (\d+) minutes before this event'
SAME_ACCOUNT = r'(?:of|from) (?:the same|this) account'
EARLIER = r'(?:earlier|previous)'
NEW_PAYEE_SUM = (
    rf'the (?:(?:sum|total) of (?:the )?(?:amounts of {EARLIER} transfers|{EARLIER} transfer amounts)'
    rf'|total amount of {EARLIER} transfers) {SAME_ACCOUNT}'
)
NEW_HISTORICAL_PAYEE = (
    r'to (?:new payees|payees (?:whose (?:first[ -]paid date|first payment date|date of first payment) '
    r'(?:is|was) (?:missing or null|null or missing|absent or null|null or absent|missing|absent|null)'
    r'|(?:the|this) customer (?:has|had) (?:never|not) paid before))'
)
PAYMENT_HISTORY_WORDINGS = (
    ('f.out_new_sum_90m', re.compile(rf'{NEW_PAYEE_SUM} {NEW_HISTORICAL_PAYEE},? {HISTORY_WINDOW}')),
    ('f.out_new_sum_90m', re.compile(rf'{NEW_PAYEE_SUM} {HISTORY_WINDOW},? {NEW_HISTORICAL_PAYEE}')),
    ('f.bills_20m', re.compile(rf'the number of {EARLIER} bill payments {SAME_ACCOUNT} {HISTORY_WINDOW}')),
    ('f.tr_max_60m', re.compile(
        rf'the largest (?:amount of {EARLIER} transfers|{EARLIER} transfer amount) {SAME_ACCOUNT} {HISTORY_WINDOW}'
    )),
    ('f.cash_max_45m', re.compile(
        rf'the largest (?:amount of {EARLIER} mfs cash-outs|{EARLIER} mfs cash-out amount) '
        rf'{SAME_ACCOUNT} {HISTORY_WINDOW}'
    )),
    ('f.dev_big_60m', re.compile(
        rf'the number of {EARLIER} transfers or mfs cash-outs (?:of|on) the same device whose amount is '
        rf'(?:at least 10000(?: taka)?|10000(?: taka)? or more) {HISTORY_WINDOW}'
    )),
    ('f.small_card_10m', re.compile(
        rf'the number of {EARLIER} card payments (?:of|on) the same card '
        rf'(?:whose amount is|with (?:an? )?amount(?: of)?) '
        rf'(?:(?:at most|no more than) 100(?: taka)?|100(?: taka)? or less) {HISTORY_WINDOW}'
    )),
)

CARD_SCOPE = rf'(?:on|of) (?:the same|this) card {HISTORY_WINDOW}'
CARD_INCLUSION = r'(?:,? (including|excluding) this (?:card payment|payment|event)(?: if it qualifies)?)?'
CARD_HISTORY_WORDINGS = (
    ('count', re.compile(rf'the number of (?:{EARLIER} )?card payments {CARD_SCOPE}{CARD_INCLUSION}')),
    ('max', re.compile(
        rf'the largest (?:amount of (?:{EARLIER} )?card payments|(?:{EARLIER} )?card payment amount) '
        rf'{CARD_SCOPE}{CARD_INCLUSION}'
    )),
)

WINDOW = re.compile(r'\b\d+(?= minutes before this event\b)')
WINDOW_PUBLISHING_PATTERNS = frozenset(
    WINDOW.sub('{window}', phrase) for phrase, key in ALIAS.items() if key in FEATURES and WINDOW.search(phrase)
)


REASON_PHRASES = {
    'account takeover': 'ACCOUNT_TAKEOVER', 'mule activity': 'MULE_ACTIVITY',
    'social engineering scam': 'SOCIAL_ENGINEERING_SCAM', 'card testing': 'CARD_TESTING',
    'dormant reactivation': 'DORMANT_REACTIVATION', 'no fraud reason': 'NONE',
}
QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
ACTION = re.compile(r'\b(approve|hold|decline) it\b', re.IGNORECASE)
END_WORDS = re.compile(r"(?:and\s+)?(?:(?:do not|don't) check any further rules|keep checking the rest)\b", re.IGNORECASE)
OUTCOME_REASON = re.compile(r'\b(?:as (?:an? )?|with )(?:' + '|'.join(REASON_PHRASES) + r')\b', re.IGNORECASE)
NEW_PAYEE_TRANSFER = re.compile(
    r"(?:whether )?(?:it's a transfer|(?:it|this|this event) is a transfer|(?:the|this) transfer is) to a payee "
    r"(?:they|this customer|the customer) (?:(?:(?:have|has) )?never|(?:have|has) not) paid before"
)
HOME_LOCATION = re.compile(
    r"(?:whether )?the (?:event|payment|transaction) (?:location|place) (?:is exactly|exactly matches) "
    r"(?:the|this) customer(?:'s)? home (?:location|place)"
)
BENEFICIARY_MINUTES = re.compile(
    r"the (?:number of )?(?:(?:full|whole) )?minutes since (?:the|this) customer (?:last|most recently) added "
    r"(?:this payee|this transfer's payee) as a beneficiary"
)
CONFIRMED_PAYEE = re.compile(
    r"(?:the payee|this payee|this transfer's payee) (?:has been|was) confirmed as a fraudster by the (?:bank's )?analysts"
    r'|(?:the )?analysts have confirmed (?:this|the) payee as a fraudster'
)
RECENT_BENEFICIARY = re.compile(
    r"(?:the|this) customer (?:last )?added (?:this payee|this transfer's payee) as a beneficiary "
    r'(\d+) minutes ago or (less|more)'
)
PLAIN_ENUM = {
    **{word.lower(): word for word in ('NPSB', 'BEFTN', 'RTGS', 'INTERNAL', 'STUDENT', 'SALARIED',
                                     'BUSINESS', 'ELDERLY', 'EXPAT_FAMILY', 'GENERAL', 'ONLINE', 'POS', 'FRAUD', 'LEGIT')},
    'internal transfer': 'INTERNAL', 'salaried customer': 'SALARIED', 'elderly customer': 'ELDERLY',
    'point of sale': 'POS', 'legitimate': 'LEGIT', '60 or more': '60+',
    'transfer': 'TRANSFER', 'mfs cash-out': 'MFS_CASHOUT', 'card payment': 'CARD_TXN',
    'bill payment': 'BILL_PAY', 'login': 'LOGIN', 'sim swap': 'SIM_SWAP', 'device change': 'DEVICE_CHANGE',
    'password reset': 'PASSWORD_RESET', 'beneficiary add': 'BENEFICIARY_ADD',
    'salary credit': 'SALARY_CREDIT', 'incoming remittance': 'REMITTANCE_IN', 'analyst verdict': 'ANALYST_VERDICT',
}


def parts(text: str) -> tuple[str, str, str, bool, bool]:
    text = text.strip().replace('’', "'") if '"' not in text else text.strip()
    masked = QUOTED.sub(lambda hit: ' ' * len(hit[0]), text).replace('’', "'")
    actions = list(ACTION.finditer(masked))
    stop = END_WORDS.search(masked)
    if len(actions) != 1 or stop is None:
        raise CompileError('Missing or ambiguous outcome')
    action = actions[0]
    decision = action[1].upper()
    after_action = masked[action.end():]
    reasons = [code for phrase, code in REASON_PHRASES.items()
               if re.search(r'\b(?:as (?:an? )?|with )' + phrase + r'\b', after_action, re.IGNORECASE)]
    if len(reasons) != 1:
        raise CompileError('Missing or ambiguous reason')
    freeze = re.search(r'\bfreeze the account\b', after_action, re.IGNORECASE) is not None
    if freeze and decision != 'DECLINE':
        raise CompileError('Freeze requires DECLINE')
    if prefix := re.match(r'(?:if|when)\s+', masked, re.IGNORECASE):
        condition = re.sub(r'\bthen\s*$', '', text[prefix.end():action.start()].strip()).strip(' ,;')
    else:
        boundary = re.search(r'\b(?:when|if)\s+', after_action, re.IGNORECASE)
        if boundary is None:
            raise CompileError('Missing condition')
        start = action.end() + boundary.end()
        end = stop.start() if stop.start() >= start else len(text)
        condition = text[start:end].strip(' .;,')
        condition = re.sub(r'\.?\s*once (?:that|it) matches[,\s]*$', '', condition, flags=re.IGNORECASE).strip(' .;,')
    return condition, decision, reasons[0], freeze, 'keep checking' not in stop[0].lower()


def named(fact: str, op: str, value: Any = None) -> dict[str, Any]:
    return {'fact': fact, 'op': op, 'value': value}


def has_published_outcome(text: str) -> bool:
    # These three outcome markers are mandatory independent of where the condition is placed.
    stripped = QUOTED.sub(' ', text).replace('’', "'")
    return (bool(re.search(r'\b(?:approve|hold|decline)\b', stripped, re.IGNORECASE))
            and OUTCOME_REASON.search(stripped) is not None and END_WORDS.search(stripped) is not None)


def literal(text: str, quoted: tuple[str, ...]) -> Any:
    text = re.sub(r'^the (?:string|number) ', '', text.strip())
    if match := re.fullmatch(r'@q(\d+)@', text):
        return quoted[int(match[1])]
    if re.fullmatch(r'-?\d+(?: taka| minutes?| days?)?', text):
        return int(text.split()[0])
    if text in ('true', 'false', 'null'):
        return {'true': True, 'false': False, 'null': None}[text]
    if text.removeprefix('a ').removeprefix('an ') in PLAIN_ENUM:
        return PLAIN_ENUM[text.removeprefix('a ').removeprefix('an ')]
    raise CompileError('Unsupported local literal')


def fact_name(phrase: str) -> str:
    if re.fullmatch(r"the (?:(?:payment|transaction|transfer|customer) memo|customer's note)"
                    r"(?:'s (?:complete|full|exact) (?:text|contents))?", phrase):
        return 'event.memo'
    phrase = re.sub(r'\b(?:in|during) the (?:last|past|preceding|previous) (\d+) minutes(?: before this (?:one|event|transfer|transaction|payment))?\b',
                    r'in the \1 minutes before this event', phrase)
    phrase = re.sub(r'\bminutes before this (?:one|transfer|transaction|payment)\b', 'minutes before this event', phrase)
    if phrase.startswith('the number of '):
        phrase = phrase.replace('from this account', 'from the same account')
        phrase = re.sub(r'failed login attempts\b', 'failed logins', phrase)
        phrase = re.sub(r'failed logins of this customer\b', 'failed logins by this customer', phrase)
        phrase = re.sub(rf'^the number of {EARLIER} {re.escape(OUT)} {SAME_ACCOUNT}\b',
                        f'the number of {OUT} from the same account', phrase)
        phrase = re.sub(r'^the number of distinct sending accounts among (earlier )?transfers to the same payee account\b',
                        r'the number of distinct sending accounts for \1transfers to this payee account', phrase)
        phrase = re.sub(r'\bcard payments (?:made with|on) this card\b', 'card payments on the same card', phrase)
        phrase = re.sub(r'^the number of (?:previous |earlier )?card payments ', 'the number of earlier card payments ', phrase)
    if match := re.fullmatch(r'the number of distinct accounts that sent transfers to this payee account in the (\d+) minutes before this event, (including|excluding) this (?:transfer|event)', phrase):
        minutes, inclusion = match.groups()
        if inclusion == 'including':
            phrase = f'the number of distinct sending accounts for transfers to this payee account in the {minutes} minutes before this event{INCLUDE}'
        else:
            phrase = f'the number of distinct sending accounts for earlier transfers to this payee account in the {minutes} minutes before this event'
    if phrase in ALIAS:
        return ALIAS[phrase]
    if BENEFICIARY_MINUTES.fullmatch(phrase):
        return 'counterparty.mins_since_beneficiary_add'
    if HOME_LOCATION.fullmatch(phrase):
        return 'txn.geo_is_home'
    if re.fullmatch(r'the number of (?:dhaka calendar days|calendar days in dhaka) '
                    r'since (?:this|the) customer first paid (?:this payee|the transfer payee)', phrase):
        return 'counterparty.first_seen_days'
    if NEW_PAYEE_TRANSFER.fullmatch(phrase):
        return 'counterparty.is_new'
    for key, pattern in PAYMENT_HISTORY_WORDINGS:
        if match := pattern.fullmatch(phrase):
            return key if int(match[1]) == FEATURES[key].minutes else UNKNOWN
    for op, pattern in CARD_HISTORY_WORDINGS:
        if match := pattern.fullmatch(phrase):
            return CARD_HISTORY_WINDOWS.get((op, int(match[1]), match[2] == 'including'), UNKNOWN)
    if WINDOW.sub('{window}', phrase) in WINDOW_PUBLISHING_PATTERNS:
        return UNKNOWN
    raise CompileError('Unrecognized local fact wording')


def leaf(text: str, quoted: tuple[str, ...]) -> dict[str, Any]:
    if (re.fullmatch(r'(?:(?:the|this) customer is )?aged 60 or more', text)
            or (text.endswith(' is 60 or more')
                and ALIAS.get(text.removesuffix(' is 60 or more')) == 'event.customer.age_band')):
        return named('event.customer.age_band', 'eq', '60+')
    if match := re.fullmatch(r"(?:the customer's sim was swapped|their sim was swapped|the customer's latest sim swap was) (\d+) minutes ago or (less|more)", text):
        return named('f.mins_since_sim_swap', 'lte' if match[2] == 'less' else 'gte', int(match[1]))
    if ALIAS.get(text) == 'counterparty.is_new' or NEW_PAYEE_TRANSFER.fullmatch(text):
        return named('counterparty.is_new', 'eq', True)
    if ALIAS.get(text) == 'txn.geo_is_home' or HOME_LOCATION.fullmatch(text):
        return named('txn.geo_is_home', 'eq', True)
    if CONFIRMED_PAYEE.fullmatch(text):
        return named('counterparty.confirmed_fraud', 'eq', True)
    if match := RECENT_BENEFICIARY.fullmatch(text):
        return named('counterparty.mins_since_beneficiary_add', 'lte' if match[2] == 'less' else 'gte', int(match[1]))
    if match := re.fullmatch(r'(?:the|this) card (?:was|is) used (?:at (?:a )?)?(point of sale|online)', text):
        return named('event.entry_mode', 'eq', 'POS' if match[1] == 'point of sale' else 'ONLINE')
    if match := re.fullmatch(r"(?:it is|it's|this event is) (?:a |an )?(.+)", text):
        name = PLAIN_ENUM.get(match[1])
        if name in {'TRANSFER', 'MFS_CASHOUT', 'CARD_TXN', 'BILL_PAY', 'LOGIN', 'SIM_SWAP', 'DEVICE_CHANGE',
                    'PASSWORD_RESET', 'BENEFICIARY_ADD', 'SALARY_CREDIT', 'REMITTANCE_IN', 'ANALYST_VERDICT'}:
            return named('event.type', 'eq', name)
    if match := re.fullmatch(
        r'(?:(?:(?:the|this) transfer|it) (?:is|was) )?sent by (npsb|beftn|rtgs|internal)', text,
    ):
        return named('event.rail', 'eq', match[1].upper())
    if match := re.fullmatch(
        r'(?:the|this) customer has failed to log in (?:(\d+) or more|at least (\d+)) times? in the '
        r'(?:(\d+) minutes before this (?:event|one)|(?:last|past|preceding|previous) (\d+) minutes)', text,
    ):
        window = int(match[3] or match[4])
        return named(FAILED_LOGIN_WINDOWS.get(window, UNKNOWN), 'gte', int(match[1] or match[2]))
    if match := re.fullmatch(r'(?:the account has already sent (\d+) or more|this account already made at least (\d+)) outgoing payments? \([^()]+\) in the (\d+) minutes before this one', text):
        key = 'f.out_cnt_60m' if match[3] == '60' else f'f.out_count_{match[3]}m'
        return named(key if key in FEATURES else UNKNOWN, 'gte', int(match[1] or match[2]))
    missing = ' is missing or null'
    if text.endswith(missing):
        return named(fact_name(text[:-len(missing)]), 'is_missing')
    for phrase, op in ((' contains any of', 'contains_any'), (' is none of', 'not_in'), (' is one of', 'in')):
        if phrase not in text:
            continue
        subject, _, rest = text.partition(phrase)
        fact = fact_name(subject)
        if 'an empty list' in rest:
            return named(fact, op, [])
        if ':' not in rest:
            raise CompileError('List needs explicit values')
        values = re.split(r',\s*(?:and\s+)?|\s+and\s+', rest.split(':', 1)[1].strip())
        return named(fact, op, [literal(value, quoted) for value in values])
    operators = ((' is not equal to ', 'neq'), (' is something other than ', 'neq'), (' does not equal ', 'neq'),
                 (' is equal to ', 'eq'), (' equals ', 'eq'), (' is exactly ', 'eq'),
                 (' is at least ', 'gte'), (' is no more than ', 'lte'),
                 (' is more than ', 'gt'), (' is less than ', 'lt'))
    for phrase, op in operators:
        if phrase in text:
            subject, _, value = text.rpartition(phrase)
            return named(fact_name(subject), op, literal(value, quoted))
    if match := re.fullmatch(r'(.+) is (-?\d+)(?: taka)? or (more|less)', text):
        return named(fact_name(match[1]), 'gte' if match[3] == 'more' else 'lte', int(match[2]))
    if match := re.fullmatch(r'(.+) is (-?\d+)(?: taka)?', text):
        return named(fact_name(match[1]), 'eq', int(match[2]))
    if match := re.fullmatch(r'(.+) is (.+)', text):
        return named(fact_name(match[1]), 'eq', literal(match[2], quoted))
    raise CompileError('Unrecognized local predicate wording')


def split_top(text: str, separator: str) -> list[str]:
    segments: list[str] = []
    start = depth = 0
    separators = re.compile(r'\(|\)|' + separator)
    for match in separators.finditer(text):
        if match[0] == '(':
            depth += 1
        elif match[0] == ')':
            depth -= 1
        elif depth == 0:
            segments.append(text[start:match.start()].strip(' ,'))
            start = match.end()
    if not segments:
        return [text]
    return [*segments, text[start:].strip(' ,')]


def split_connectors(text: str, joiner: str) -> list[str]:
    return split_top(text, r',?\s+' + joiner + r'\s+(?!(?:more|less|null)\b)')


def binary_group(text: str, joiner: str, quoted: tuple[str, ...], depth: int) -> list[dict[str, Any]]:
    pieces = split_connectors(text, joiner)
    if not 2 <= len(pieces) <= 12:
        # Defer unfamiliar or unusually wide binary wording to the provider.
        raise CompileError('Local binary group has no clear boundary')
    glue = f' {joiner} '
    for i in range(1, len(pieces)):
        try:
            left = grouped(glue.join(pieces[:i]), quoted, depth + 1)
            right = grouped(glue.join(pieces[i:]), quoted, depth + 1)
        except CompileError:
            continue
        return [left, right]
    raise CompileError('Invalid nested binary group')


def condition_tree(text: str) -> dict[str, Any]:
    quoted: list[str] = []

    def protect(match: re.Match[str]) -> str:
        try:
            quoted.append(json.loads(match[0]))
        except ValueError as exc:
            raise CompileError('Invalid quoted value') from exc
        return f'@q{len(quoted) - 1}@'

    normalized = ' '.join(QUOTED.sub(protect, text).replace('’', "'").lower().split())
    return grouped(normalized, tuple(quoted), 0)


def unwrap_parentheses(text: str) -> str:
    if not (text.startswith('(') and text.endswith(')')):
        return text
    opens: list[int] = []
    closes: dict[int, int] = {}
    for match in re.finditer(r'[()]', text):
        if match[0] == '(':
            opens.append(match.start())
        elif opens:
            closes[opens.pop()] = match.end()
        else:
            return text
    if opens:
        return text
    start, end = 0, len(text)
    while closes.get(start) == end:
        start += 1
        end -= 1
        while start < end and text[start] == ' ':
            start += 1
        while start < end and text[end - 1] == ' ':
            end -= 1
    return text[start:end]


def grouped(text: str, quoted: tuple[str, ...], depth: int) -> dict[str, Any]:
    if depth > 5 or not text:
        raise CompileError('Invalid local condition depth')
    text = unwrap_parentheses(text.strip(' ,.'))
    negation = 'it is not the case that '
    if text.startswith(negation):
        return {'not': grouped(text[len(negation):], quoted, depth + 1)}
    if text.startswith('all of an empty list of conditions'):
        return {'all': []}
    if text.startswith('any of an empty list of conditions'):
        return {'any': []}
    for prefix, op, count in (
        ('all of these: ', 'all', None),
        ('any one of these: ', 'any', None),
        ('three things: ', 'all', 3),
        ('three things come together: ', 'all', 3),
    ):
        if text.startswith(prefix):
            rest = text[len(prefix):]
            # Qualifiers and literal lists can contain commas inside a predicate.
            separator = (r';\s*' if ';' in rest else
                         r',(?!\s*(?:(?:including|excluding) this\b|ignoring case:|'
                         r'in the (?:(?:last|past|preceding|previous) )?\d+ minutes\b|'
                         r'(?:and\s+)?(?:@q\d+@|-?\d+|true|false|null)(?=\s*(?:,|$))))'
                         r'\s*(?:(?:and|or)\s+)?')
            pieces = split_top(rest, separator)
            if len(pieces) < 2 or (count is not None and len(pieces) != count):
                raise CompileError('Local parser requires explicit spoken-list boundaries')
            return {op: [grouped(piece, quoted, depth + 1) for piece in pieces]}
    text = text.removeprefix('on top of both of those ')
    for prefix, op, joiner in (('both ', 'all', 'and'), ('either ', 'any', 'or')):
        if text.startswith(prefix):
            return {op: binary_group(text[len(prefix):], joiner, quoted, depth)}
    try:
        return leaf(text, quoted)
    except CompileError:
        segments = split_connectors(text, 'and')
        if len(segments) > 1:
            return {'all': [grouped(segment, quoted, depth + 1) for segment in segments]}
        raise

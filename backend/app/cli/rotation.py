"""Switch one account to the momentum-rotation strategy.

Saves the rotation allocation preset (up to a third per coin, memecoins
included) and clears the watchlist. It does not start the bot or change the
trading book: start it from the dashboard, in Paper mode first.
"""
import argparse
import json
from dataclasses import asdict
from app.db.session import SessionLocal
from app.models.user import User
from app.models.portfolio import BotState
from app.services.risk_service import get_risk_config, risk_manager_from_config
from app.services.momentum_policy import rotation_preset


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user-id', type=int, required=True)
    args=parser.parse_args()
    with SessionLocal() as db:
        if db.get(User,args.user_id) is None:
            parser.error('Account does not exist')
        config=rotation_preset(get_risk_config(db,args.user_id))
        risk=risk_manager_from_config(config)
        state=db.query(BotState).filter_by(user_id=args.user_id).first()
        if state:
            state.watchlist=[]
            state.watchlist_updated_at=None
        db.commit()
        print(json.dumps({'user_id':args.user_id,'risk':asdict(risk),
            'message':'Rotation saved. Bot running state and trading book are unchanged.'},indent=2))


if __name__=='__main__':
    main()

from datetime import datetime, timedelta, timezone
from enum import Enum
import math, os, threading, time
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

DATABASE_URL = os.getenv('DATABASE_URL', 'sqlite:///./dispatchos.db')
SECRET_KEY = os.getenv('SECRET_KEY', 'dev-secret-change-me')
ALGORITHM = 'HS256'
engine = create_engine(DATABASE_URL, connect_args={'check_same_thread': False} if DATABASE_URL.startswith('sqlite') else {})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
pwd = CryptContext(schemes=['bcrypt'], deprecated='auto')
oauth2 = OAuth2PasswordBearer(tokenUrl='/api/auth/login')

class Base(DeclarativeBase): pass
class Role(str, Enum): admin='admin'; rider='rider'
class OrderStatus(str, Enum): placed='placed'; accepted='accepted'; rider_assigned='rider_assigned'; picked_up='picked_up'; delivered='delivered'; cancelled='cancelled'

class User(Base):
    __tablename__='users'; id: Mapped[int]=mapped_column(primary_key=True); name: Mapped[str]=mapped_column(String(120)); email: Mapped[str]=mapped_column(String(180), unique=True, index=True); hashed_password: Mapped[str]=mapped_column(String(255)); role: Mapped[str]=mapped_column(String(20)); is_active: Mapped[bool]=mapped_column(Boolean, default=True); created_at: Mapped[datetime]=mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
class Store(Base):
    __tablename__='stores'; id: Mapped[int]=mapped_column(primary_key=True); name: Mapped[str]=mapped_column(String(120)); address: Mapped[str]=mapped_column(String(255)); latitude: Mapped[float]=mapped_column(Float); longitude: Mapped[float]=mapped_column(Float); is_active: Mapped[bool]=mapped_column(Boolean, default=True)
class Rider(Base):
    __tablename__='riders'; id: Mapped[int]=mapped_column(primary_key=True); user_id: Mapped[int]=mapped_column(ForeignKey('users.id'), unique=True); rider_code: Mapped[str]=mapped_column(String(20), unique=True); latitude: Mapped[float]=mapped_column(Float); longitude: Mapped[float]=mapped_column(Float); availability: Mapped[str]=mapped_column(String(20), default='available'); created_at: Mapped[datetime]=mapped_column(DateTime, default=lambda: datetime.now(timezone.utc)); user=relationship(User)
class Order(Base):
    __tablename__='orders'; id: Mapped[int]=mapped_column(primary_key=True); order_number: Mapped[str]=mapped_column(String(30), unique=True, index=True); store_id: Mapped[int]=mapped_column(ForeignKey('stores.id')); customer_name: Mapped[str]=mapped_column(String(120)); customer_phone: Mapped[str]=mapped_column(String(30)); customer_latitude: Mapped[float]=mapped_column(Float); customer_longitude: Mapped[float]=mapped_column(Float); amount: Mapped[float]=mapped_column(Float); status: Mapped[str]=mapped_column(String(30), default=OrderStatus.placed.value, index=True); rider_id: Mapped[Optional[int]]=mapped_column(ForeignKey('riders.id'), nullable=True); created_at: Mapped[datetime]=mapped_column(DateTime, default=lambda: datetime.now(timezone.utc)); accepted_at: Mapped[Optional[datetime]]=mapped_column(DateTime); assigned_at: Mapped[Optional[datetime]]=mapped_column(DateTime); picked_up_at: Mapped[Optional[datetime]]=mapped_column(DateTime); delivered_at: Mapped[Optional[datetime]]=mapped_column(DateTime); cancelled_at: Mapped[Optional[datetime]]=mapped_column(DateTime); cancellation_reason: Mapped[Optional[str]]=mapped_column(String(255)); store=relationship(Store); rider=relationship(Rider)
class History(Base):
    __tablename__='order_status_history'; id: Mapped[int]=mapped_column(primary_key=True); order_id: Mapped[int]=mapped_column(ForeignKey('orders.id')); old_status: Mapped[Optional[str]]=mapped_column(String(30)); new_status: Mapped[str]=mapped_column(String(30)); changed_by: Mapped[str]=mapped_column(String(80)); timestamp: Mapped[datetime]=mapped_column(DateTime, default=lambda: datetime.now(timezone.utc)); notes: Mapped[Optional[str]]=mapped_column(Text)
class Alert(Base):
    __tablename__='alerts'; id: Mapped[int]=mapped_column(primary_key=True); title: Mapped[str]=mapped_column(String(180)); description: Mapped[str]=mapped_column(Text); severity: Mapped[str]=mapped_column(String(20), default='info'); is_read: Mapped[bool]=mapped_column(Boolean, default=False); order_id: Mapped[Optional[int]]=mapped_column(ForeignKey('orders.id')); created_at: Mapped[datetime]=mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))

Base.metadata.create_all(engine)
def db():
    s=SessionLocal()
    try: yield s
    finally: s.close()
def token_for(u): return jwt.encode({'sub':str(u.id),'exp':datetime.now(timezone.utc)+timedelta(hours=12)}, SECRET_KEY, algorithm=ALGORITHM)
def current_user(token=Depends(oauth2), s:Session=Depends(db)):
    try: uid=int(jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])['sub'])
    except (JWTError, KeyError, ValueError): raise HTTPException(401,'Invalid or expired token')
    u=s.get(User,uid)
    if not u or not u.is_active: raise HTTPException(401,'Inactive user')
    return u
def admin(u=Depends(current_user)):
    if u.role!='admin': raise HTTPException(403,'Administrator access required')
    return u
def haversine(a,b,c,d):
    r=6371; p=math.pi/180; x=(c-a)*p; y=(d-b)*p; return 2*r*math.asin(math.sqrt(math.sin(x/2)**2+math.cos(a*p)*math.cos(c*p)*math.sin(y/2)**2))
def active_count(s,rid): return s.scalar(select(func.count(Order.id)).where(Order.rider_id==rid, Order.status.in_([OrderStatus.rider_assigned.value,OrderStatus.picked_up.value]))) or 0
def transition(s,o,new,actor,notes=''):
    allowed={OrderStatus.placed.value:[OrderStatus.accepted.value,OrderStatus.cancelled.value],OrderStatus.accepted.value:[OrderStatus.rider_assigned.value,OrderStatus.cancelled.value],OrderStatus.rider_assigned.value:[OrderStatus.picked_up.value],OrderStatus.picked_up.value:[OrderStatus.delivered.value]}
    if new not in allowed.get(o.status,[]): raise HTTPException(409,f'Invalid transition {o.status} → {new}')
    old=o.status; o.status=new; now=datetime.now(timezone.utc)
    for k,v in [('accepted',OrderStatus.accepted.value),('assigned',OrderStatus.rider_assigned.value),('picked_up',OrderStatus.picked_up.value),('delivered',OrderStatus.delivered.value),('cancelled',OrderStatus.cancelled.value)]:
        if new==v: setattr(o,k+'_at',now)
    s.add(History(order_id=o.id,old_status=old,new_status=new,changed_by=actor,notes=notes)); return o

class LoginOut(BaseModel): access_token:str; token_type:str='bearer'
class OrderCreate(BaseModel): store_id:int; customer_name:str; customer_phone:str; customer_latitude:float; customer_longitude:float; amount:float=Field(gt=0)
class Availability(BaseModel): availability:str
class UserOut(BaseModel): model_config=ConfigDict(from_attributes=True); id:int; name:str; email:str; role:str

app=FastAPI(title='BeRAM DispatchOS', version='1.0.0')
app.add_middleware(CORSMiddleware, allow_origins=os.getenv('CORS_ORIGINS','http://localhost:5173').split(','), allow_credentials=True, allow_methods=['*'], allow_headers=['*'])
@app.get('/health')
def health(): return {'status':'ok','service':'dispatchos'}
@app.post('/api/auth/login',response_model=LoginOut)
def login(form:OAuth2PasswordRequestForm=Depends(),s:Session=Depends(db)):
    u=s.scalar(select(User).where(User.email==form.username))
    if not u or not pwd.verify(form.password,u.hashed_password): raise HTTPException(401,'Incorrect email or password')
    return {'access_token':token_for(u),'token_type':'bearer'}
@app.get('/api/auth/me',response_model=UserOut)
def me(u=Depends(current_user)): return u
def order_json(s,o):
    return {'id':o.id,'order_number':o.order_number,'store':o.store.name,'store_id':o.store_id,'customer_name':o.customer_name,'customer_phone':o.customer_phone,'customer_latitude':o.customer_latitude,'customer_longitude':o.customer_longitude,'amount':o.amount,'status':o.status,'rider':o.rider.user.name if o.rider else None,'rider_id':o.rider_id,'created_at':o.created_at,'delivered_at':o.delivered_at}
@app.get('/api/orders')
def orders(status_filter:Optional[str]=Query(None,alias='status'), search:Optional[str]=None, limit:int=50, s:Session=Depends(db),u=Depends(current_user)):
    q=select(Order).order_by(Order.created_at.desc()).limit(min(limit,200))
    if status_filter: q=q.where(Order.status==status_filter)
    if search: q=q.where(Order.order_number.contains(search)|Order.customer_name.contains(search))
    if u.role=='rider': q=q.where(Order.rider_id==s.scalar(select(Rider.id).where(Rider.user_id==u.id)))
    return [order_json(s,o) for o in s.scalars(q).all()]
@app.post('/api/orders')
def create_order(data:OrderCreate,s:Session=Depends(db),u=Depends(admin)):
    if not s.get(Store,data.store_id): raise HTTPException(404,'Store not found')
    o=Order(order_number=f'BR-{int(datetime.now().timestamp())%1000000}',**data.model_dump()); s.add(o); s.flush(); s.add(History(order_id=o.id,new_status='placed',changed_by=u.email)); s.add(Alert(title='New order waiting',description=f'{o.order_number} needs acceptance',severity='info',order_id=o.id)); s.commit(); s.refresh(o); return order_json(s,o)
@app.post('/api/orders/{oid}/accept')
def accept(oid:int,s:Session=Depends(db),u=Depends(admin)):
    o=s.get(Order,oid)
    if not o: raise HTTPException(404,'Order not found')
    transition(s,o,'accepted',u.email)
    riders=s.scalars(select(Rider).where(Rider.availability=='available')).all(); eligible=[r for r in riders if active_count(s,r.id)<2]
    if eligible:
        r=min(eligible,key=lambda x:haversine(x.latitude,x.longitude,o.store.latitude,o.store.longitude)); dist=haversine(r.latitude,r.longitude,o.store.latitude,o.store.longitude); o.rider_id=r.id; transition(s,o,'rider_assigned',u.email,f'Nearest available rider, {dist:.1f} km from store'); s.add(Alert(title='Rider assigned',description=f'{r.user.name} assigned to {o.order_number}',severity='success',order_id=o.id))
    else: s.add(Alert(title='No rider available',description=f'{o.order_number} is accepted and awaiting assignment',severity='warning',order_id=o.id))
    s.commit(); s.refresh(o); return order_json(s,o)
@app.post('/api/orders/{oid}/cancel')
def cancel(oid:int,s:Session=Depends(db),u=Depends(admin)):
    o=s.get(Order,oid)
    if not o: raise HTTPException(404,'Order not found')
    transition(s,o,'cancelled',u.email,'Cancelled by administrator'); o.cancellation_reason='Cancelled by administrator'; s.add(Alert(title='Order cancelled',description=f'{o.order_number} was cancelled',severity='warning',order_id=o.id)); s.commit(); return order_json(s,o)
@app.get('/api/orders/{oid}/history')
def history(oid:int,s:Session=Depends(db),u=Depends(current_user)): return [h.__dict__|{'_sa_instance_state':None} for h in s.scalars(select(History).where(History.order_id==oid).order_by(History.timestamp)).all()]
def rider_json(s,r): return {'id':r.id,'rider_code':r.rider_code,'name':r.user.name,'email':r.user.email,'latitude':r.latitude,'longitude':r.longitude,'availability':r.availability,'active_orders':active_count(s,r.id),'capacity':2-active_count(s,r.id),'completed_orders':s.scalar(select(func.count(Order.id)).where(Order.rider_id==r.id,Order.status=='delivered')) or 0}
@app.get('/api/riders')
def riders(s:Session=Depends(db),u=Depends(current_user)): return [rider_json(s,r) for r in s.scalars(select(Rider)).all()]
@app.get('/api/riders/me')
def rider_me(s:Session=Depends(db),u=Depends(current_user)):
    r=s.scalar(select(Rider).where(Rider.user_id==u.id));
    if not r: raise HTTPException(404,'Rider profile not found')
    return rider_json(s,r)
@app.patch('/api/riders/me/availability')
def rider_availability(data:Availability,s:Session=Depends(db),u=Depends(current_user)):
    r=s.scalar(select(Rider).where(Rider.user_id==u.id));
    if not r or data.availability not in ['available','offline']: raise HTTPException(400,'Invalid availability')
    r.availability=data.availability; s.commit(); return rider_json(s,r)
@app.get('/api/stores')
def stores(s:Session=Depends(db),u=Depends(current_user)): return [{'id':x.id,'name':x.name,'address':x.address,'latitude':x.latitude,'longitude':x.longitude} for x in s.scalars(select(Store)).all()]
@app.get('/api/alerts')
def alerts(s:Session=Depends(db),u=Depends(current_user)): return [{'id':a.id,'title':a.title,'description':a.description,'severity':a.severity,'is_read':a.is_read,'order_id':a.order_id,'created_at':a.created_at} for a in s.scalars(select(Alert).order_by(Alert.created_at.desc()).limit(20)).all()]
@app.patch('/api/alerts/{aid}/read')
def read_alert(aid:int,s:Session=Depends(db),u=Depends(admin)): a=s.get(Alert,aid); a.is_read=True; s.commit(); return {'ok':True}
@app.get('/api/dispatch/overview')
def dispatch(s:Session=Depends(db),u=Depends(current_user)):
    return {'orders':[order_json(s,o) for o in s.scalars(select(Order).where(Order.status.in_(['rider_assigned','picked_up'])).limit(100)).all()],'riders':[rider_json(s,r) for r in s.scalars(select(Rider)).all()],'stores': [{'id':x.id,'name':x.name,'latitude':x.latitude,'longitude':x.longitude} for x in s.scalars(select(Store)).all()]}
@app.get('/api/analytics/overview')
def analytics(s:Session=Depends(db),u=Depends(current_user)):
    rows=s.execute(select(Order.status,func.count(Order.id)).group_by(Order.status)).all(); counts={k:v for k,v in rows}; total=sum(counts.values()); delivered=counts.get('delivered',0); riders_n=s.scalar(select(func.count(Rider.id)).where(Rider.availability=='available')) or 0
    return {'total_orders':total,'active_deliveries':counts.get('rider_assigned',0)+counts.get('picked_up',0),'delivered_orders':delivered,'cancelled_orders':counts.get('cancelled',0),'available_riders':riders_n,'busy_riders':s.scalar(select(func.count(Rider.id)).where(Rider.availability=='busy')) or 0,'status_breakdown':counts,'completion_rate':round(delivered/total*100,1) if total else 0}

def seed():
    s=SessionLocal()
    if s.scalar(select(User).where(User.email=='admin@beram.demo')): s.close(); return
    admin_u=User(name='Aarav Mehta',email='admin@beram.demo',hashed_password=pwd.hash('DispatchOS@123'),role='admin'); s.add(admin_u); s.flush()
    stores=[('Kamptee Kitchen','Kamptee Road',21.178,79.061),('Orange Bean Cafe','Civil Lines',21.145,79.088),('Lakeview Grocers','Ambazari Road',21.134,79.052),('Central Tiffin Co.','Sitabuldi',21.145,79.084),('Metro Mart','Manish Nagar',21.108,79.086)]
    ss=[]
    for n,a,lat,lon in stores: x=Store(name=n,address=a,latitude=lat,longitude=lon); s.add(x); ss.append(x)
    s.flush()
    for i in range(10):
        u=User(name=f'Rider {i+1:02}',email='rider@beram.demo' if i==0 else f'rider{i+1}@beram.demo',hashed_password=pwd.hash('Rider@123'),role='rider'); s.add(u); s.flush(); s.add(Rider(user_id=u.id,rider_code=f'R-{104+i}',latitude=21.11+(i%5)*.012,longitude=79.05+(i%4)*.012,availability='available'))
    s.flush()
    statuses=['placed','accepted','rider_assigned','picked_up','delivered','cancelled']
    riders_list=s.scalars(select(Rider)).all()
    for i in range(60):
        st=statuses[i%len(statuses)]; created=datetime.now(timezone.utc)-timedelta(hours=i*2); o=Order(order_number=f'BR-{1000+i}',store_id=ss[i%5].id,customer_name=f'Customer {i+1}',customer_phone=f'+91 98{i:08}',customer_latitude=21.10+(i%8)*.01,customer_longitude=79.03+(i%9)*.01,amount=round(180+(i*37)%1200,2),status=st,created_at=created); 
        if st in ['rider_assigned','picked_up','delivered']: o.rider_id=riders_list[i%10].id; o.assigned_at=created+timedelta(minutes=10)
        if st in ['picked_up','delivered']: o.picked_up_at=created+timedelta(minutes=35)
        if st=='delivered': o.delivered_at=created+timedelta(minutes=58)
        if st=='cancelled': o.cancelled_at=created+timedelta(minutes=125); o.cancellation_reason='Not accepted within 2 minutes'
        s.add(o)
    s.commit(); s.close()
seed()


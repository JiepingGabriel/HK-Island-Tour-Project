# app.py
import csv
import json
from datetime import datetime
import requests
import os
from flask import Flask, render_template, redirect, url_for, flash, request, session, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField, IntegerField, SelectMultipleField, RadioField, \
    TextAreaField, widgets
from wtforms.validators import DataRequired, Length, Email, EqualTo, ValidationError, Optional, NumberRange
from flask_bcrypt import Bcrypt
from flask_login import LoginManager, UserMixin, login_user, logout_user, current_user, login_required
from dotenv import load_dotenv

# Load .env if present
load_dotenv()

# --- 1. 初始化和配置 ---
app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('FLASK_SECRET_KEY', 'a_very_secret_key_please_change_it')
app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv('DATABASE_URI', 'sqlite:///site.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
bcrypt = Bcrypt(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message = '请先登录以访问此页面。'
login_manager.login_message_category = 'info'

# --- AMap 配置（从环境变量加载） ---
# Web服务API Key（后端路径规划）
AMAP_WEB_SERVICE_KEY = os.getenv('AMAP_WEB_SERVICE_KEY') or os.getenv('AMAP_API_KEY')
# Web端JS API Key（前端地图显示）
AMAP_JS_API_KEY = os.getenv('AMAP_JS_API_KEY') or os.getenv('AMAP_API_KEY')
# 安全密钥（JS API安全验证）
AMAP_SCODE = os.getenv('AMAP_SCODE')

# 兼容旧配置
MAP_API_KEY = AMAP_JS_API_KEY  # 保持向后兼容

if not AMAP_WEB_SERVICE_KEY:
    print("⚠️ 警告: 未检测到 AMAP_WEB_SERVICE_KEY，后端路径规划将无法使用。")
if not AMAP_JS_API_KEY:
    print("⚠️ 警告: 未检测到 AMAP_JS_API_KEY，前端地图显示将无法使用。")
if not AMAP_SCODE:
    print("ℹ️ 提示: 未检测到 AMAP_SCODE（安全码）。如有使用请设置环境变量 AMAP_SCODE。")

# --- 2. 数据库模型 (User, SavedRoute) ---
@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(20), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(60), nullable=False)

    def __repr__(self):
        return f"User('{self.username}', '{self.email}')"

class SavedRoute(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    route_name = db.Column(db.String(100), nullable=False)
    start_point = db.Column(db.String(200), nullable=False)
    location_ids_json = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    user = db.relationship('User', backref=db.backref('saved_routes', lazy=True))

    def __repr__(self):
        return f"SavedRoute('{self.route_name}', '{self.created_at}')"

# --- 3. 表单 (WTForms) ---
class RegistrationForm(FlaskForm):
    username = StringField('用户名', validators=[DataRequired(), Length(min=2, max=20)])
    email = StringField('邮箱', validators=[DataRequired(), Email()])
    password = PasswordField('密码', validators=[DataRequired()])
    confirm_password = PasswordField('确认密码', validators=[DataRequired(), EqualTo('password', message='两次输入的密码必须一致')])
    submit = SubmitField('注册')

    def validate_username(self, username):
        user = User.query.filter_by(username=username.data).first()
        if user:
            raise ValidationError('该用户名已被使用，请选择其他用户名。')

    def validate_email(self, email):
        user = User.query.filter_by(email=email.data).first()
        if user:
            raise ValidationError('该邮箱已被注册，请使用其他邮箱。')

class LoginForm(FlaskForm):
    email = StringField('邮箱', validators=[DataRequired(), Email()])
    password = PasswordField('密码', validators=[DataRequired()])
    submit = SubmitField('登录')

class SaveRouteForm(FlaskForm):
    route_name = StringField('路线名称', validators=[DataRequired(), Length(min=1, max=100)])
    submit = SubmitField('确认收藏')

class DeleteForm(FlaskForm):
    submit = SubmitField('删除')

class SearchForm(FlaskForm):
    starting_position = StringField('出发位置', validators=[DataRequired(message="出发位置是必填项")])
    destination_location = StringField('目的地', validators=[DataRequired(message="终点位置是必填项")])
    duration = IntegerField('预估时长 (小时)', validators=[DataRequired(message="预估时长是必填项"), NumberRange(min=1, max=12)], default=3)
    transport_pref = SelectMultipleField('主要交通方式 (可多选)', choices=[('walk', '步行 🚶'), ('mtr', 'MTR 🚇'), ('bus', '巴士 🚌'), ('taxi', '出租车 🚖'), ('mixed', '混合使用 🔄')], widget=widgets.ListWidget(prefix_label=False), option_widget=widgets.CheckboxInput(), validators=[Optional()])
    walking_acceptance = RadioField('步行接受度 (1-5)', choices=[('1','1'),('2','2'),('3','3'),('4','4'),('5','5')], validators=[Optional()], default='3')
    cuisine_pref = SelectMultipleField('菜系选择 (请选择1-3项)', choices=[('ChaChaanTeng','港式茶餐厅'),('Cantonese','传统粤菜'),('DimSum','中式点心'),('Taiwanese','台湾小吃'),('Japanese','日本料理'),('Korean','韩国烤肉'),('Thai','泰国菜'),('Western','西餐')], widget=widgets.ListWidget(prefix_label=False), option_widget=widgets.CheckboxInput(), validators=[Optional()])
    dining_budget = RadioField('餐饮预算 (1-5)', choices=[('1','< 50 '),('2','50-100'),('3','100-200'),('4','200-500'),('5',' > 500 HKD')], validators=[Optional()], default='3')
    dietary_requirements = StringField('特殊饮食需求', validators=[Optional()])
    rating_choices = [('1','★☆☆☆☆'),('2','★★☆☆☆'),('3','★★★☆☆'),('4','★★★★☆'),('5','★★★★★')]
    attraction_pref_history = RadioField('历史与文化', choices=rating_choices, default='1')
    attraction_pref_nature = RadioField('自然风光类', choices=rating_choices, default='1')
    attraction_pref_shopping = RadioField('购物商城类', choices=rating_choices, default='1')
    attraction_pref_movie = RadioField('香港电影打卡类', choices=rating_choices, default='1')
    attraction_pref_cityscape = RadioField('城市风貌类', choices=rating_choices, default='1')
    attraction_pref_amusement = RadioField('游乐设施', choices=rating_choices, default='1')
    itinerary_pref = RadioField('游览行程偏好 (1-10)', choices=[(str(i), str(i)) for i in range(1,11)], default='5')
    traveling_group = RadioField('出游人群', choices=[('solo','独自旅行'),('couple','情侣约会'),('family','家庭出游'),('friends','朋友结伴'),('business','商务出行')], validators=[Optional()], default='friends')
    photo_importance = RadioField('拍照重要性 (1-5)', choices=[('1','1'),('2','2'),('3','3'),('4','4'),('5','5')], default='3')
    special_interest = StringField('特殊兴趣点', validators=[Optional()])
    other_requirements = TextAreaField('其他特殊需求', validators=[Optional()])
    discovery_pref = SelectMultipleField('探索偏好', choices=[('classic','经典必访'),('unique','小众特色'),('local','本地人推荐'),('social','网红热门')], widget=widgets.ListWidget(prefix_label=False), option_widget=widgets.CheckboxInput(), validators=[Optional()])
    submit = SubmitField('提交需求表单')

# --- 4. AI / 推荐相关（保留你原有结构） ---
def get_ai_recommendations(form_data):
    recommendations = []
    try:
        budget_pref = int(form_data['dining_budget'])
    except:
        budget_pref = 3
    cuisine_prefs = set(form_data.get('cuisine_pref', []))
    desired_attraction_types = set()
    attraction_map = {
        'attraction_pref_history': 'Historical',
        'attraction_pref_nature': 'Nature',
        'attraction_pref_shopping': 'Shopping',
        'attraction_pref_movie': 'Movie',
        'attraction_pref_cityscape': 'Cityscape',
        'attraction_pref_amusement': 'Amusement'
    }
    for key, tag in attraction_map.items():
        try:
            if int(form_data.get(key, 1)) >= 4:
                desired_attraction_types.add(tag)
        except:
            pass

    group_pref = form_data.get('traveling_group', 'friends')
    itinerary_pref = 'DeepExperience' if int(form_data.get('itinerary_pref', 5)) <= 5 else 'EfficientCheckIn'

    # 调试信息
    print(f"[AI Sim Debug] 用户偏好:")
    print(f"  - budget_pref: {budget_pref}")
    print(f"  - cuisine_prefs: {cuisine_prefs}")
    print(f"  - desired_attraction_types: {desired_attraction_types}")
    print(f"  - group_pref: {group_pref}")
    print(f"  - itinerary_pref: {itinerary_pref}")

    try:
        with open('locations_db.csv', mode='r', encoding='utf-8-sig') as file:
            reader = csv.DictReader(file)
            total_rows = 0
            for row in reader:
                total_rows += 1
                # 检查必需字段是否存在
                if not all(k in row for k in ('id','cost_level','attraction_type','cuisine_type','group_suitability','itinerary_style')):
                    print(f"[AI Sim Debug] 跳过行 {row.get('id', '?')}: 缺少必需字段")
                    continue

                # 预算筛选
                try:
                    cost_level = int(row['cost_level'])
                except:
                    print(f"[AI Sim Debug] 跳过行 {row.get('id', '?')}: cost_level 格式错误")
                    continue
                if cost_level > budget_pref:
                    print(f"[AI Sim Debug] 跳过 {row.get('name', '?')}: 预算超出 (cost={cost_level}, pref={budget_pref})")
                    continue

                # 菜系和景点类型匹配（更宽松的逻辑）
                row_cuisines = set(row['cuisine_type'].split(';')) if row.get('cuisine_type') else set()
                is_food_match = (not cuisine_prefs) or (cuisine_prefs.intersection(row_cuisines))
                row_attractions = set(row['attraction_type'].split(';')) if row.get('attraction_type') else set()
                is_attraction_match = (not desired_attraction_types) or (desired_attraction_types.intersection(row_attractions))

                # 如果是纯餐饮点（NA景点），需要匹配餐饮偏好
                if 'NA' in row_attractions and not is_food_match and cuisine_prefs:
                    print(f"[AI Sim Debug] 跳过 {row.get('name', '?')}: 纯餐饮但不匹配菜系")
                    continue
                # 如果是纯景点（NA餐饮），需要匹配景点偏好
                if 'NA' in row_cuisines and not is_attraction_match and desired_attraction_types:
                    print(f"[AI Sim Debug] 跳过 {row.get('name', '?')}: 纯景点但不匹配类型")
                    continue

                # 人群匹配（宽松：只要在列表中即可）
                row_groups = set(row['group_suitability'].split(';')) if row.get('group_suitability') else set()
                if row_groups and group_pref not in row_groups:
                    print(f"[AI Sim Debug] 跳过 {row.get('name', '?')}: 不适合 {group_pref} (适合: {row_groups})")
                    continue

                # 游览风格匹配（改为宽松匹配：如果用户没有强烈偏好则都接受）
                # 不再要求完全匹配，只要不是完全相反即可
                # 注释掉严格匹配
                # if itinerary_pref != row.get('itinerary_style'):
                #     continue

                print(f"[AI Sim Debug] ✓ 推荐 {row.get('name', '?')}")
                recommendations.append(row)

            print(f"[AI Sim Debug] 总共扫描了 {total_rows} 行数据")
    except FileNotFoundError:
        print("错误：locations_db.csv 文件未找到。")
        return []
    except Exception as e:
        print(f"读取CSV时发生未知错误: {e}")
        import traceback
        traceback.print_exc()
        return []

    print(f"[AI Sim] 找到了 {len(recommendations)} 个推荐地点。")
    return recommendations

# --- 4b. call_deepseek_api (完整恢复) ---
def call_deepseek_api(form_data):
    """
    本地 AI (Ollama Mistral) 调用版本
    - 支持自动检测 Ollama 状态
    - 防止 502 / ConnectionError
    - 自动回退到模拟推荐逻辑
    """
    import os, json, requests
    from time import sleep

    # 确保不走代理
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"

    HF_API_URL = "http://127.0.0.1:11434/api/generate"
    MODEL_NAME = "mistral:7b"  # 修改为完整的模型名称
    MAX_PROMPT_LENGTH = 8000

    print(f"[DEBUG] 当前使用模型接口: {HF_API_URL}")
    print("[AI Local Ollama] 正在调用本地模型 Mistral...")

    # 检查 Ollama 服务状态
    try:
        health = requests.get("http://127.0.0.1:11434/api/tags", timeout=3)
        if health.status_code != 200:
            print(f"[AI Local Ollama] ⚠️ Ollama 服务异常 (status={health.status_code})，尝试恢复。")
            return [r['id'] for r in get_ai_recommendations(form_data)]
    except Exception as e:
        print(f"[AI Local Ollama] ❌ 无法连接到本地 Ollama，请确保已运行: ollama serve ({e})")
        return [r['id'] for r in get_ai_recommendations(form_data)]

    # 读取知识库
    def get_full_db_content():
        try:
            with open('locations_db.csv', mode='r', encoding='utf-8-sig') as file:
                reader = csv.reader(file)
                header = next(reader)
                content = "\n".join([";".join(row) for row in reader])
                return f"Header: {';'.join(header)}\nData:\n{content}"
        except Exception as e:
            print(f"Error reading CSV for RAG: {e}")
            return ""

    db_content = get_full_db_content()
    if not db_content:
        print("❌ 错误：无法读取地点知识库。")
        return [r['id'] for r in get_ai_recommendations(form_data)]

    # 构造提示词
    prompt = f"""
        你是一个专业的香港港岛旅游路线规划师。
        请根据【用户偏好】，从【地点知识库】中选择最合适的地点。

        【用户偏好】:
        - 预估时长: {form_data.get('duration')}
        - 餐饮预算等级 (1-5, 5为最高): {form_data.get('dining_budget')}
        - 菜系偏好: {', '.join(form_data.get('cuisine_pref') or []) or '未指定'}
        - 景点兴趣 (1-5星):
            - 历史文化 (对应 'Historical'): {form_data.get('attraction_pref_history')}
            - 自然风光 (对应 'Nature'): {form_data.get('attraction_pref_nature')}
            - 购物商城 (对应 'Shopping'): {form_data.get('attraction_pref_shopping')}
            - 电影打卡 (对应 'Movie'): {form_data.get('attraction_pref_movie')}
            - 城市风貌 (对应 'Cityscape'): {form_data.get('attraction_pref_cityscape')}
            - 游乐设施 (对应 'Amusement'): {form_data.get('attraction_pref_amusement')}
        - 出游人群 (对应 'group_suitability'): {form_data.get('traveling_group')}
        - 游览风格 (1: 深度体验; 10: 高效打卡): {form_data.get('itinerary_pref')}
        - 拍照重要性 (1-5, 5为最高): {form_data.get('photo_importance')}
        - 探索偏好 (对应 'discovery_tags'): {', '.join(form_data.get('discovery_pref') or []) or '未指定'}
        - 特殊兴趣点: {form_data.get('special_interest') or '无'}

        【地点知识库 (CSV 格式, 分号分隔)】:
        {db_content}

        【你的任务】:
        1. 逐一分析【地点知识库】中的每一行。
        2. 严格根据【用户偏好】进行筛选。
            - 餐饮点 (cost_level) 必须 <= 用户的餐饮预算等级。
            - 菜系偏好 (cuisine_type) 必须匹配。
            - 景点偏好 (attraction_type) 必须匹配。
            - 人群 (group_suitability) 必须匹配。
            - 游览风格 (itinerary_style) 必须匹配。
            - 探索偏好 (discovery_tags) 必须匹配。
        3. 返回一个 JSON 数组，其中只包含你推荐的地点的 "id" 列表。
        4. 确保返回的 id 是数字类型。

        例如: [1, 5, 3, 8]

        请只返回 JSON 数组，不要包含任何其他解释性文字。
        """

    # 限制 prompt 长度防止崩溃
    if len(prompt) > MAX_PROMPT_LENGTH:
        prompt = prompt[:MAX_PROMPT_LENGTH]
        print("⚠️ 提示词过长，已截断至 8000 字符以内。")

    headers = {"Content-Type": "application/json"}
    payload = {
        "model": MODEL_NAME,
        "prompt": prompt,
        "stream": False
    }

    # 打印调试信息
    print("[AI Local Ollama] Payload ->", json.dumps(payload)[:300] + "...")

    try:
        response = requests.post(
            HF_API_URL,
            headers=headers,
            data=json.dumps(payload),
            timeout=180
        )

        if response.status_code == 502:
            print(f"[AI Local Ollama] ⚠️ 收到 502 (Bad Gateway)，可能模型崩溃。尝试等待后重试一次。")
            sleep(2)
            response = requests.post(
                HF_API_URL,
                headers=headers,
                data=json.dumps(payload),
                timeout=180
            )

        response.raise_for_status()
        data = response.json()

        # 解析 Ollama 响应格式（兼容你之前的实现）
        content_str = data.get("response", "")
        if not content_str:
            print(f"[AI Local Ollama] ⚠️ 模型返回空响应: {data}")
            return [r['id'] for r in get_ai_recommendations(form_data)]

        # 提取 JSON 数组
        json_start, json_end = content_str.find("["), content_str.rfind("]") + 1
        if json_start == -1 or json_end <= 0:
            print(f"[AI Local Ollama] ⚠️ 未找到 JSON 数组，原始响应:\n{content_str[:300]}")
            return [r['id'] for r in get_ai_recommendations(form_data)]

        json_str = content_str[json_start:json_end]
        recommended_ids = json.loads(json_str)

        if not isinstance(recommended_ids, list):
            raise ValueError("AI 返回的不是列表")

        print(f"[AI Local Ollama] ✅ 成功获取推荐 ID: {recommended_ids}")
        # 返回字符串ID列表，和你其它代码兼容
        return [str(i) for i in recommended_ids]

    except requests.exceptions.ConnectionError as e:
        print(f"[AI Local Ollama] ❌ 无法连接 Ollama: {e}")
    except requests.exceptions.Timeout:
        print("[AI Local Ollama] ❌ 请求超时，请稍后重试。")
    except requests.exceptions.JSONDecodeError:
        print(f"[AI Local Ollama] ⚠️ 无法解析响应 JSON，请检查输出格式。")
        print(f"原始响应: {response.text[:300]}")
    except Exception as e:
        print(f"[AI Local Ollama] ❌ 推理失败: {e}")

    print("[AI Local Ollama] ⚙️ 回退到模拟推荐逻辑。")
    return [r['id'] for r in get_ai_recommendations(form_data)]

# --- 5. 坐标读取与缓存（改进） ---
LOCATION_CACHE = {}
def load_location_names_and_details():
    """将 CSV 中 name -> {id, longitude, latitude} 加载到缓存"""
    global LOCATION_CACHE
    LOCATION_CACHE = {}
    try:
        with open('locations_db.csv', mode='r', encoding='utf-8-sig') as file:
            reader = csv.DictReader(file)
            count = 0
            skipped = 0
            for row in reader:
                name = row.get('name')
                lng = row.get('longitude')
                lat = row.get('latitude')
                if name and lng and lat:
                    try:
                        LOCATION_CACHE[name] = {
                            'id': row.get('id'),
                            'longitude': float(lng),
                            'latitude': float(lat)
                        }
                        count += 1
                    except ValueError:
                        skipped += 1
                        continue
            print(f"[App Init] 成功加载 {count} 个地点到缓存中 (跳过 {skipped} 个)。")
    except FileNotFoundError:
        print("错误：locations_db.csv 文件未找到，无法预加载地点。")
    except Exception as e:
        print(f"[App Init] 严重错误: 无法加载 locations_db.csv 到缓存: {e}")

def get_coords_from_db(address_string):
    """从 CSV 中安全获取经纬度并返回 [lng, lat]（float），找不到返回 None"""
    if not address_string:
        return None
    # 优先从缓存读取
    if LOCATION_CACHE.get(address_string):
        entry = LOCATION_CACHE[address_string]
        return [entry['longitude'], entry['latitude']]
    # 退回到文件扫描（兼容）
    try:
        with open('locations_db.csv', mode='r', encoding='utf-8-sig') as file:
            reader = csv.DictReader(file)
            for row in reader:
                if row.get('name') == address_string:
                    lng = row.get('longitude')
                    lat = row.get('latitude')
                    if lng and lat:
                        try:
                            return [float(lng), float(lat)]
                        except ValueError:
                            print(f"[Geo] 非法坐标格式: {lng}, {lat} for {address_string}")
                            return None
    except Exception as e:
        print(f"在 CSV 中查找坐标时出错: {e}")
    return None

def get_locations_by_ids(ids):
    """根据地点ID列表，从CSV文件中检索完整的地点信息。"""
    locations = []
    if not ids:
        return []
    # 兼容 [{'id': '1'}, ...] 或 ['1','2']
    if isinstance(ids[0], dict) and 'id' in ids[0]:
        ids = [str(item['id']) for item in ids]
    id_set = set(str(i) for i in ids)
    try:
        with open('locations_db.csv', mode='r', encoding='utf-8-sig') as file:
            reader = csv.DictReader(file)
            for row in reader:
                if row.get('id') in id_set:
                    locations.append(row)
    except FileNotFoundError:
        print("错误：locations_db.csv 文件未找到。")
        return []
    except Exception as e:
        print(f"读取CSV时发生未知错误: {e}")
        return []
    # 保持输入顺序（若需要严格顺序，可在调用处调整）
    return sorted(locations, key=lambda x: ids.index(x['id']) if x.get('id') in ids else 0)

# --- 6. 页面路由（保留你的原有路由并增强 /route） ---
@app.route('/')
@app.route('/home')
def home():
    return render_template('home.html')

@app.route('/introduction')
def introduction():
    return render_template('introduction.html')

@app.route('/scenic')
def scenic():
    return render_template('scenic.html')

@app.route('/food')
def food():
    return render_template('food.html')

@app.route('/transportation')
def transportation():
    return render_template('transportation.html')

@app.route('/shopping')
def shopping():
    return render_template('shopping.html')

@app.route('/climate')
def climate():
    return render_template('climate.html')

@app.route('/history')
def history():
    return render_template('history.html')

@app.route('/search', methods=['GET', 'POST'])
def search():
    form = SearchForm()
    if request.method == 'GET':
        location_names = list(LOCATION_CACHE.keys())
        return render_template('search.html', title='定制路线', form=form, location_names=location_names)
    if form.validate_on_submit():
        form_data = form.data
        start_str = form.starting_position.data
        end_str = form.destination_location.data
        start_details = LOCATION_CACHE.get(start_str)
        end_details = LOCATION_CACHE.get(end_str)
        start_coords = [start_details['longitude'], start_details['latitude']] if start_details else None
        end_coords = [end_details['longitude'], end_details['latitude']] if end_details else None
        start_id = start_details['id'] if start_details else None
        end_id = end_details['id'] if end_details else None

        # 使用本地 AI（call_deepseek_api），若失败则回退到模拟推荐
        try:
            recommended_locations_ids = call_deepseek_api(form_data)
            if not recommended_locations_ids:
                recommended_locations_ids = [r['id'] for r in get_ai_recommendations(form_data)]
        except Exception as e:
            print(f"[AI] 推荐失败，回退模拟: {e}")
            recommended_locations_ids = [r['id'] for r in get_ai_recommendations(form_data)]

        filtered_ids = []
        if recommended_locations_ids:
            for loc_id in recommended_locations_ids:
                if str(loc_id) != str(start_id) and str(loc_id) != str(end_id):
                    filtered_ids.append(loc_id)

        print(f"AI 推荐: {recommended_locations_ids}, 过滤后 (移除起点/终点): {filtered_ids}")
        recommended_locations = get_locations_by_ids(filtered_ids)
        session['recommendations'] = recommended_locations
        session['starting_position'] = start_str
        session['destination_location'] = end_str
        session['start_point_coords'] = start_coords
        session['end_point_coords'] = end_coords

        return redirect(url_for('detail_select'))

    location_names = list(LOCATION_CACHE.keys())
    return render_template('search.html', title='定制路线', form=form, location_names=location_names)

@app.route('/detail_select', methods=['GET', 'POST'])
def detail_select():
    if request.method == 'POST':
        selected_ids = request.form.getlist('selected_locations')
        session['final_locations_ids'] = selected_ids
        return redirect(url_for('route'))
    locations = session.get('recommendations', [])
    return render_template('detail_select.html', title='地点选择', locations=locations)

@app.route('/route')
def route():
    final_ids = session.get('final_locations_ids', [])
    starting_position_str = session.get('starting_position', '未指定出发点')
    destination_location_str = session.get('destination_location', '未指定终点')
    final_locations = get_locations_by_ids(final_ids) if final_ids else []
    start_coords = get_coords_from_db(starting_position_str)
    end_coords = get_coords_from_db(destination_location_str)
    form = SaveRouteForm()
    if not MAP_API_KEY:
        flash('地图功能未配置：AMAP_API_KEY 缺失。', 'warning')
    return render_template('route.html',
                           title='您的专属路线',
                           locations=final_locations,
                           start_point_str=starting_position_str,
                           end_point_str=destination_location_str,
                           start_point_coords=start_coords,
                           end_point_coords=end_coords,
                           form=form,
                           map_scode=AMAP_SCODE,
                           map_api_key=MAP_API_KEY)

@app.route('/reset_search')
def reset_search():
    session.pop('recommendations', None)
    session.pop('starting_position', None)
    session.pop('final_locations_ids', None)
    flash('您的规划已重置，我们重新开始吧。', 'info')
    return redirect(url_for('search'))

@app.route('/save_route', methods=['POST'])
@login_required
def save_route():
    form = SaveRouteForm()
    if form.validate_on_submit():
        start_point = session.get('starting_position')
        location_ids = session.get('final_locations_ids')
        if not start_point or not location_ids:
            flash('无法保存路线：会话已过期或数据丢失。', 'danger')
            return redirect(url_for('route'))
        location_ids_json = json.dumps(location_ids)
        new_save = SavedRoute(
            route_name=form.route_name.data,
            start_point=start_point,
            location_ids_json=location_ids_json,
            user_id=current_user.id
        )
        db.session.add(new_save)
        db.session.commit()
        flash(f"路线 '{form.route_name.data}' 已成功收藏！", 'success')
        return redirect(url_for('my'))
    else:
        flash('保存失败：请输入有效的路线名称。', 'danger')
        return redirect(url_for('route'))

@app.route('/route/load/<int:route_id>')
@login_required
def load_saved_route(route_id):
    route_to_load = SavedRoute.query.get_or_404(route_id)
    if route_to_load.user_id != current_user.id:
        flash('您没有权限访问该路线。', 'danger')
        return redirect(url_for('my'))
    session['starting_position'] = route_to_load.start_point
    session['final_locations_ids'] = json.loads(route_to_load.location_ids_json)
    flash(f"已成功加载路线: {route_to_load.route_name}", 'info')
    return redirect(url_for('route'))

@app.route('/delete_route/<int:route_id>', methods=['POST'])
@login_required
def delete_route(route_id):
    form = DeleteForm()
    if form.validate_on_submit():
        route_to_delete = SavedRoute.query.get_or_404(route_id)
        if route_to_delete.user_id != current_user.id:
            flash('您没有权限删除该路线。', 'danger')
            return redirect(url_for('my'))
        db.session.delete(route_to_delete)
        db.session.commit()
        flash(f"路线 '{route_to_delete.route_name}' 已被删除。", 'success')
    else:
        flash('删除失败。', 'danger')
    return redirect(url_for('my'))

@app.route('/my')
@login_required
def my():
    saved_routes = SavedRoute.query.filter_by(user_id=current_user.id).order_by(SavedRoute.created_at.desc()).limit(20).all()
    delete_form = DeleteForm()
    return render_template('my.html', saved_routes=saved_routes, delete_form=delete_form)

@app.route('/overview')
def overview():
    return render_template('overview.html')

# --- 7. 新增：后端 AMap 路线代理（Driving） ---
@app.route('/amap_route_proxy', methods=['POST'])
def amap_route_proxy():
    """
    后端代理高德 Driving REST API，避免浏览器跨域 / 地区访问问题。
    请求 body (JSON):
    {
        "origin": "lng,lat",
        "destination": "lng,lat",
        "waypoints": "lng,lat;lng,lat" (可选)
    }
    返回：高德原始 JSON 响应（Content-Type: application/json）
    """
    data = request.get_json(silent=True) or {}
    origin = data.get('origin')
    destination = data.get('destination')
    waypoints = data.get('waypoints')  # optional

    # 使用Web服务API Key
    if not AMAP_WEB_SERVICE_KEY:
        return jsonify({"error": "AMAP_WEB_SERVICE_KEY not configured on server"}), 500
    if not origin or not destination:
        return jsonify({"error": "origin and destination required"}), 400

    url = "https://restapi.amap.com/v3/direction/driving"
    params = {
        "key": AMAP_WEB_SERVICE_KEY,  # 使用Web服务API Key
        "origin": origin,
        "destination": destination,
        "extensions": "all"  # 请求更多信息
    }
    if waypoints:
        params["waypoints"] = waypoints

    print(f"[AMap Proxy] 调用路径规划 API: origin={origin}, dest={destination}")

    try:
        r = requests.get(url, params=params, timeout=10)
        print(f"[AMap Proxy] 响应状态码: {r.status_code}")
        if r.status_code != 200:
            print(f"[AMap Proxy] 错误响应: {r.text[:200]}")
        # 直接返回高德的 JSON 文本
        return r.text, r.status_code, {"Content-Type": "application/json"}
    except requests.exceptions.RequestException as e:
        print(f"[Proxy] 请求高德失败: {e}")
        return jsonify({"error": str(e)}), 502

# --- 8. 认证路由（保留原有） ---
@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('home'))
    form = RegistrationForm()
    if form.validate_on_submit():
        hashed_password = bcrypt.generate_password_hash(form.password.data).decode('utf-8')
        user = User(username=form.username.data, email=form.email.data, password_hash=hashed_password)
        db.session.add(user)
        db.session.commit()
        flash('您的帐户已创建！现在可以登录了。', 'success')
        return redirect(url_for('login'))
    return render_template('register.html', title='注册', form=form)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('home'))
    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data).first()
        if user and bcrypt.check_password_hash(user.password_hash, form.password.data):
            login_user(user)
            flash('登录成功！', 'success')
            return redirect(url_for('home'))
        else:
            flash('登录失败。请检查邮箱和密码是否正确。', 'danger')
    return render_template('login.html', title='登录', form=form)

@app.route('/logout')
def logout():
    logout_user()
    session.clear()
    return redirect(url_for('home'))

# --- 启动应用 ---
if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    load_location_names_and_details()
    print(f"[Startup] 配置检查:")
    print(f"  - AMAP_WEB_SERVICE_KEY (后端路径规划): {'✓ SET' if AMAP_WEB_SERVICE_KEY else '✗ MISSING'}")
    print(f"  - AMAP_JS_API_KEY (前端地图显示): {'✓ SET' if AMAP_JS_API_KEY else '✗ MISSING'}")
    print(f"  - AMAP_SCODE (安全密钥): {'✓ SET' if AMAP_SCODE else '✗ MISSING'}")
    app.run(debug=True)

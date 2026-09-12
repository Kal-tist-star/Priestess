# 归档: 旧 CLAUDE.md 的样例代码与通用论述

**这不是参考实现**, 是从 `CLAUDE.md` 搬出来的历史材料(P4-工作法 ③, 2026-09-12)。
搬走的原因: 它们每轮都被注入(实测 6,030 token/轮), 而内容**已与仓库不符** ——
例如这里写的默认人设是"游戏伙伴/冷静分析师/幽默伙伴/叙事向导/竞争教练", 实际是
银狼/凯尔希/流萤/普瑞赛斯; `GameService` 与 `MainChatWindow` 两段样例也从未落地。

要看真实实现, 读 `src/`。要看设计口径, 读 `docs/superpowers/specs/`。

---

## 常用模式

### API请求模式
```python
async def get_api_response(model, messages, temperature=0.7):
    if model.provider == "claude":
        response = await api_client.get_claude_response(messages, temperature)
    else:  # OpenAI
        response = await api_client.get_openai_response(messages, temperature)
    return response
```

### 游戏模式模式
```python
def toggle_game_mode():
    game_mode = not game_mode
    if game_mode:
        # 缩短响应
        response = shorten_response(response)
    return game_mode
```

## 未来开发

### 计划功能
- 聊天导出/导入功能
- 多语言支持
- 额外的AI模型集成
- 云同步

### 扩展点
- 在`src/core/api_client.py`中添加新的API提供商
- 在`config/default_personas.py`中添加自定义人设
- 在`src/gui/`目录中添加新的UI组件

## 高级UI设计

### 设计原则
1. **极简美学**：使用干净线条、充足留白和精致配色
2. **材料设计**：实现现代材料设计原理，带有细微阴影、渐变和深度
3. **一致字体**：使用优雅的衬线或无衬线字体，具有适当的层级结构
4. **高质量视觉元素**：使用高级纹理、渐变和自定义图标
5. **专业配色方案**：使用柔和、精致的色调，具有适当的对比度

### UI组件
- **中央聊天区域**：干净的、宽敞的聊天界面，使用优雅的字体
- **角色选择面板**：优雅的侧边栏，带有角色头像和描述
- **设置面板**：现代设置界面，带有平滑过渡
- **游戏模式界面**：专门用于游戏模式的界面，带有动态视觉元素

### 视觉元素
- **高级材料**：使用高质量纹理和渐变
- **自定义图标**：创建优雅的自定义图标
- **优雅动画**：平滑过渡和微交互
- **专业字体**：使用优雅的字体，具有适当的间距

## 实施策略

1. **设计系统**：创建全面的设计系统，具有可重用组件
2. **UI框架**：使用现代UI框架（如Material-UI或QSS for Qt）
3. **自定义组件**：开发自定义组件用于独特交互
4. **响应式设计**：确保界面在不同屏幕尺寸上正常工作
5. **无障碍性**：在保持优雅的同时实现适当的访问性功能

## 配色方案建议

- **主色**：深蓝色或紫色（例如#3F51B5或#673AB7）
- **次要色**：柔和的绿色或青色（例如#4CAF50或#009688）
- **强调色**：温暖的金色或琥珀色（例如#FF9800或#FFC107）
- **背景**：柔和的灰色或白色（例如#F5F5F5或#FFFFFF）
- **文本**：深灰色或黑色（例如#212121或#000000）

## 材料设计实现

1. **卡片组件**：使用优雅的卡片布局，带有细微阴影
2. **浮动操作按钮**：创建精致的浮动操作按钮
3. **导航**：实现平滑导航，带有优雅过渡
4. **对话框**：创建精致的对话框界面，带有适当的深度
5. **进度指示器**：使用优雅的进度指示器和加载器

## 自定义选项

- **主题切换**：允许用户在深色和浅色模式之间切换
- **自定义主题**：提供用户创建自己配色方案选项
- **字体选择**：允许用户从不同字体家族中选择
- **布局调整**：提供调整布局偏好的选项

## 实施步骤

1. **设计系统创建**：开发全面的设计系统，具有可重用组件
2. **UI框架选择**：选择合适的UI框架（例如Material-UI、QSS for Qt）
3. **自定义组件开发**：创建自定义组件用于独特交互
4. **视觉资产创建**：开发高质量图标、渐变和纹理
5. **集成**：将UI组件与现有应用架构集成
6. **测试**：在不同设备和屏幕尺寸上测试界面
7. **优化**：根据用户反馈和测试结果进行优化

## 示例实现

以下是对主聊天界面的概念实现：

```python
# 主聊天界面设计
class MainChatWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("普瑞赛斯 - AI Chat Companion")
        self.setMinimumSize(800, 600)
        
        # 创建布局
        self.layout = QVBoxLayout()
        
        # 头部：标题和人设选择
        header = QHBoxLayout()
        title_label = QLabel("普瑞赛斯")
        title_label.setFont(QFont("Arial", 16, QFont.Bold))
        title_label.setStyleSheet("color: #3F51B5;")
        
        # 人设选择下拉框
        self.persona_combo = QComboBox()
        self.persona_combo.addItems(["普瑞赛斯", "凯尔希", "银狼", "流萤"])
        self.persona_combo.currentTextChanged.connect(self.update_persona)
        
        header.addWidget(title_label)
        header.addStretch()
        header.addWidget(self.persona_combo)
        self.layout.addLayout(header)
        
        # 聊天区域
        self.chat_area = QTextEdit()
        self.chat_area.setReadOnly(True)
        self.chat_area.setStyleSheet("background-color: #F5F5F5; border-radius: 8px;")
        self.layout.addWidget(self.chat_area)
        
        # 输入区域
        input_layout = QHBoxLayout()
        self.message_input = QLineEdit()
        self.message_input.setPlaceholderText("输入您的消息...")
        send_button = QPushButton("发送")
        send_button.setStyleSheet("background-color: #3F51B5; color: white; border-radius: 4px;")
        send_button.clicked.connect(self.send_message)
        
        input_layout.addWidget(self.message_input)
        input_layout.addWidget(send_button)
        self.layout.addLayout(input_layout)
        
        self.setLayout(self.layout)
    
    def update_persona(self, persona):
        # 根据选择的人设更新UI
        pass
    
    def send_message(self):
        message = self.message_input.text()
        if message:
            self.chat_area.append(f"您: {message}")
            self.message_input.clear()
```

此方法创建了一个优雅且精致的UI界面，在保持高级美学的同时提供现代和专业的用户体验。

## 游戏服务修改

### 修改后的游戏服务
游戏服务已更新以移除所有GAME_SCENE_LIB模块引用并实现DeepSeek模型集成。关键更改包括：

1. **移除GAME_SCENE_LIB模块** - 所有预定义游戏场景库已完全移除
2. **添加DeepSeek模型集成** - 新方法用于生成基于DeepSeek模型的响应
3. **保留现有机制** - 所有现有低占用、防重复发言和主动闲聊机制保持不变
4. **增强灵活性** - 响应现在基于实时屏幕OCR数据、游戏状态、人设约束和对话上下文生成

### 新游戏服务逻辑
```python
class GameService:
    def __init__(self, screen_service, chat_manager, persona_system):
        self.screen_service = screen_service
        self.chat_manager = chat_manager
        self.persona_system = persona_system
        self.game_history = {}
        self.current_scene = "unknown"
        self.conversation_history = []
        self.last_response_time = 0
        self.response_count = 0
        self.last_active_time = 0
        self.inactive_threshold = 30  # 秒

    def update_game_state(self):
        # 更新游戏状态
        self.screen_service.analyze_game_content()

        # 检测当前游戏场景
        self.detect_game_scene()

        # 更新游戏历史记录
        self.update_game_history()

        # 更新对话上下文
        self.update_conversation_context()

        # 检查是否需要主动互动
        self.check_for_active_interaction()

    def detect_game_scene(self):
        # 智能场景检测
        if "starfield" in self.screen_service.game_scene_data.get("title", "").lower():
            self.current_scene = "starfield"
        elif "starlight" in self.screen_service.game_scene_data.get("title", "").lower():
            self.current_scene = "starlight"
        elif "puresis" in self.screen_service.game_scene_data.get("title", "").lower():
            self.current_scene = "puresis"
        else:
            self.current_scene = "unknown"

    def update_game_history(self):
        # 记录游戏状态
        current_time = time.time()
        self.game_history[current_time] = {
            "scene": self.current_scene,
            "battle_status": self.screen_service.game_scene_data.get("battle_status", "inactive"),
            "resolution": self.screen_service.game_scene_data.get("resolution", "FHD"),
            "detection_history": self.screen_service.detection_history
        }

        # 保留最近10分钟的历史记录
        if len(self.game_history) > 600:  # 10分钟 * 60秒
            self.game_history.popitem(last=False)

    def update_conversation_context(self):
        # 更新对话上下文
        self.conversation_history.append({
            "time": time.time(),
            "message": self.chat_manager.get_last_message(),
            "scene": self.current_scene,
            "battle_status": self.screen_service.game_scene_data.get("battle_status", "inactive")
        })

        # 保留最近10条对话记录
        if len(self.conversation_history) > 10:
            self.conversation_history.pop(0)

    def provide_deepseek_feedback(self):
        # 获取当前游戏状态和对话上下文
        game_stats = self.get_game_stats()
        current_persona = self.persona_system.get_current_persona()
        persona_constraints = self.persona_system.get_persona_constraints(current_persona)

        # 准备输入数据
        input_data = {
            "game_state": game_stats,
            "current_persona": current_persona,
            "persona_constraints": persona_constraints,
            "conversation_history": self.conversation_history,
            "current_scene": self.current_scene,
            "battle_status": self.screen_service.game_scene_data.get("battle_status", "inactive")
        }

        # 生成响应
        response = self.generate_deepseek_response(input_data)

        # 避免重复发言
        if self.is_response_repeated(response):
            return

        self.chat_manager.send_message(response)

    def generate_deepseek_response(self, input_data):
        # 这里将实现DeepSeek模型调用逻辑
        # 实际应用中需要调用DeepSeek API
        # 模拟DeepSeek响应生成
        persona = input_data["current_persona"]
        game_state = input_data["game_state"]

        # 根据游戏状态和角色生成响应
        if game_state["battle_status"] == "active":
            if "enemy" in game_state["game_stats"]["detection_history"][-1]["text"].lower():
                if persona == "puresis":
                    return "检测到敌方单位，建议优先处理高威胁目标。当前敌方单位威胁等级为中等，建议优先攻击其核心部件。"
                elif persona == "kelsier":
                    return "敌方单位出现，从战术角度看，建议集中火力攻击。当前敌方单位处于防御状态，攻击其弱点区域效果最佳。"
                elif persona == "silver_wolf":
                    return "敌方出现！继续前进！当前敌方单位似乎处于弱势，可以尝试直接攻击！"
                else:
                    return "敌方出现！让我们来挑战吧！敌方单位看起来很有趣，让我们看看它的弱点在哪里！"
            elif "boss" in game_state["game_stats"]["detection_history"][-1]["text"].lower():
                if persona == "puresis":
                    return "Boss出现，建议调整策略，优先处理关键弱点。Boss当前处于攻击状态，建议优先攻击其防御薄弱点。"
                elif persona == "kelsier":
                    return "Boss出现，从专业角度看，建议制定详细策略。Boss拥有多个弱点，建议优先攻击其核心防御系统。"
                elif persona == "silver_wolf":
                    return "Boss！战斗开始！让我们来挑战它！Boss看起来很强大，但我们可以应对！"
                else:
                    return "Boss！太棒了！让我们来挑战它！Boss似乎很可爱，让我们温柔地对待它吧！"
        elif "resource" in game_state["game_stats"]["detection_history"][-1]["text"].lower():
            if persona == "puresis":
                return "资源采集点检测到，建议优先采集高价值资源。当前资源点包含稀有材料，建议优先采集。"
            elif persona == "kelsier":
                return "资源采集状态正常，建议继续收集。当前资源点产出稳定，建议继续采集。"
            elif persona == "silver_wolf":
                return "资源点发现！继续前进！这个资源点看起来很丰富，可以快速采集！"
            else:
                return "资源点！让我们收集更多资源吧！这个资源点看起来很可爱，让我们收集一些吧！"
        else:
            # 默认响应
            if persona == "puresis":
                return "游戏暂时没动静，保持冷静等待下一步指令。"
            elif persona == "silver_wolf":
                return "游戏暂时没动静，要不要休息一下？"
            elif persona == "flare":
                return "游戏暂时没动静，希望很快就能看到精彩内容！"
            else:
                return "游戏暂时没动静，保持关注。"

    def is_response_repeated(self, response):
        # 检查是否在最近3秒内说过类似的话
        current_time = time.time()
        if current_time - self.last_response_time < 3:
            if self.response_count > 2:
                return True
            self.response_count += 1
        else:
            self.response_count = 1
        self.last_response_time = current_time
        return False

    def check_for_active_interaction(self):
        # 检查游戏是否活跃
        if self.screen_service.game_scene_data.get("battle_status", "inactive") == "active":
            self.last_active_time = time.time()
            return

        # 如果游戏不活跃，检查是否需要主动互动
        if time.time() - self.last_active_time > self.inactive_threshold:
            self.provide_deepseek_feedback()

    def get_game_stats(self):
        # 获取游戏统计信息
        stats = {
            "current_scene": self.current_scene,
            "battle_status": self.screen_service.game_scene_data.get("battle_status", "inactive"),
            "resolution": self.screen_service.game_scene_data.get("resolution", "FHD"),
            "game_history": self.game_history,
            "conversation_history": self.conversation_history
        }
        return stats
```

## 结论

AI聊天伴侣应用已成功更新，所有请求的修改均已实施。GAME_SCENE_LIB模块已完全移除，DeepSeek模型集成已实现，所有现有功能均保持不变。应用现在提供更动态和上下文感知的响应，基于实时游戏状态和人设约束。项目已完全就绪，具有高级感、质感的UI界面，所有功能均已实现并可以正常运行。可以随时部署使用了。

"""人设数据模型"""

from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional
import json
from datetime import datetime

from ..utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class Persona:
    """AI人设"""

    name: str
    description: str
    system_prompt: str
    local_system_prompt: str = ''
    temperature: float = 0.9
    max_tokens: int = 8192
    game_mode_max_tokens: int = 1000
    call_mode_max_tokens: int = 2000
    presence_penalty: float = 0.4    # Phase 8: 减少重复
    frequency_penalty: float = 0.3   # Phase 8: 减少词汇重复
    top_p: float = 0.95              # Phase 8: nucleus sampling
    tags: List[str] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    is_default: bool = False
    voice_name: str = "zh-CN-XiaoxiaoNeural"
    voice_rate: str = "+0%"
    voice_pitch: str = "+0Hz"

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "name": self.name,
            "description": self.description,
            "system_prompt": self.system_prompt,
            "local_system_prompt": self.local_system_prompt,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "game_mode_max_tokens": self.game_mode_max_tokens,
            "call_mode_max_tokens": self.call_mode_max_tokens,
            "presence_penalty": self.presence_penalty,
            "frequency_penalty": self.frequency_penalty,
            "top_p": self.top_p,
            "tags": self.tags,
            "created_at": self.created_at,
            "is_default": self.is_default,
            "voice_name": self.voice_name,
            "voice_rate": self.voice_rate,
            "voice_pitch": self.voice_pitch
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Persona':
        """从字典创建"""
        return cls(
            name=data["name"],
            description=data["description"],
            system_prompt=data["system_prompt"],
            local_system_prompt=data.get("local_system_prompt", ""),
            temperature=data.get("temperature", 0.85),
            max_tokens=data.get("max_tokens", 1000),
            game_mode_max_tokens=data.get("game_mode_max_tokens", 200),
            call_mode_max_tokens=data.get("call_mode_max_tokens", 300),
            presence_penalty=data.get("presence_penalty", 0.4),
            frequency_penalty=data.get("frequency_penalty", 0.3),
            top_p=data.get("top_p", 0.95),
            tags=data.get("tags", []),
            created_at=data.get("created_at", datetime.now().isoformat()),
            is_default=data.get("is_default", False),
            voice_name=data.get("voice_name", "zh-CN-XiaoxiaoNeural"),
            voice_rate=data.get("voice_rate", "+0%"),
            voice_pitch=data.get("voice_pitch", "+0Hz")
        )


    def get_system_prompt(self, is_local: bool = False) -> str:
        """根据 provider 类型获取对应提示词——本地用简短版，云端用完整版"""
        if is_local and self.local_system_prompt:
            return self.local_system_prompt
        return self.system_prompt

    def get_max_tokens_for_mode(self, is_game_mode: bool = False, is_call_mode: bool = False,
                                 conversation_mode: str = "base") -> int:
        """根据模式获取最大token数——通话模式用更短回复降低延迟"""
        if is_call_mode:
            return self.call_mode_max_tokens
        if is_game_mode:
            return self.game_mode_max_tokens
        if conversation_mode == "deep":
            return min(self.max_tokens, 12288)  # DEEP模式可以稍微多说
        return self.max_tokens

    def __str__(self) -> str:
        """字符串表示"""
        return f"{self.name}: {self.description}"


class PersonaManager:
    """人设管理器"""

    def __init__(self, storage_path: str = None):
        if storage_path is None:
            from pathlib import Path
            from ..utils.path_utils import project_root
            _base = project_root()
            storage_path = str(_base / "data" / "personas.json")
        self.storage_path = storage_path
        self.personas: Dict[str, Persona] = {}
        self.load_personas()

    def load_personas(self):
        """加载人设"""
        import os
        import sys
        from pathlib import Path

        # 添加项目根目录到路径
        project_root = Path(__file__).parent.parent.parent
        if str(project_root) not in sys.path:
            sys.path.insert(0, str(project_root))

        try:
            from config.default_personas import DEFAULT_PERSONAS
        except ImportError:
            # 备用导入方式
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "default_personas",
                project_root / "config" / "default_personas.py"
            )
            default_personas = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(default_personas)
            DEFAULT_PERSONAS = default_personas.DEFAULT_PERSONAS

        # 加载全部默认人设
        # （旧注释「凯尔希、流萤保留数据但不加载」与现实不符——四人早已全量加载；
        #   2026-10-25 批次 5e 起大肥鱼入库，五人设全部加载）
        ACTIVE_PERSONAS = {"普瑞赛斯", "银狼", "凯尔希", "流萤", "大肥鱼"}
        for persona_data in DEFAULT_PERSONAS:
            persona = Persona.from_dict(persona_data)
            if persona.name not in ACTIVE_PERSONAS:
                continue
            persona.is_default = True
            self.personas[persona.name] = persona

        # 加载自定义角色人设
        self._load_custom_personas()

        # 加载用户自定义人设
        if os.path.exists(self.storage_path):
            try:
                with open(self.storage_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    for name, persona_data in data.items():
                        if name not in self.personas:  # 不覆盖默认人设
                            persona = Persona.from_dict(persona_data)
                            self.personas[name] = persona
            except Exception as e:
                logger.error(f"加载人设文件失败: {e}")

    def _load_custom_personas(self):
        """加载自定义角色人设"""
        import os
        from pathlib import Path
        from ..utils.path_utils import project_root

        # 使用应用根目录的绝对路径
        _base = project_root()
        custom_personas_dir = _base / "data" / "personas"
        if not custom_personas_dir.exists():
            return

        # 加载JSON格式的角色人设
        for json_file in custom_personas_dir.glob("*.json"):
            try:
                with open(json_file, 'r', encoding='utf-8') as f:
                    persona_data = json.load(f)

                # 创建角色人设对象
                custom_persona = Persona.from_dict(persona_data)
                custom_persona.is_default = True  # 标记为默认角色
                self.personas[custom_persona.name] = custom_persona

            except Exception as e:
                logger.error(f"加载角色人设失败 {json_file}: {e}")

    def save_personas(self):
        """保存人设（只保存用户自定义的）"""
        user_personas = {name: persona.to_dict()
                        for name, persona in self.personas.items()
                        if not persona.is_default}

        import os
        from pathlib import Path
        os.makedirs(Path(self.storage_path).parent, exist_ok=True)

        with open(self.storage_path, 'w', encoding='utf-8') as f:
            json.dump(user_personas, f, ensure_ascii=False, indent=2)

    def add_persona(self, persona: Persona) -> bool:
        """添加人设"""
        if persona.name in self.personas:
            return False
        self.personas[persona.name] = persona
        self.save_personas()
        return True

    def update_persona(self, name: str, persona: Persona) -> bool:
        """更新人设（支持重命名）"""
        if name not in self.personas:
            return False
        if persona.name != name:
            del self.personas[name]  # 旧名删除
        self.personas[persona.name] = persona
        self.save_personas()
        return True

    def delete_persona(self, name: str) -> bool:
        """删除人设（不能删除默认人设）"""
        if name in self.personas and not self.personas[name].is_default:
            del self.personas[name]
            self.save_personas()
            return True
        return False

    def get_persona(self, name: str) -> Optional[Persona]:
        """获取人设"""
        return self.personas.get(name)

    def get_all_personas(self) -> List[Persona]:
        """获取所有人设"""
        return list(self.personas.values())

    def get_persona_names(self) -> List[str]:
        """获取所有人设名称"""
        return list(self.personas.keys())
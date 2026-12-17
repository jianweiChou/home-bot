"""Built-in skills and agents registered on startup."""
from core.gateway.agents.xmark_agent import XMarkAgent
from core.gateway.skills.music import MusicSkill

SKILLS = [MusicSkill()]
AGENTS = [XMarkAgent()]

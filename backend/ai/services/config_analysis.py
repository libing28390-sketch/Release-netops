"""
AI Service for Device Configuration Analysis and Security Auditing
"""
from __future__ import annotations
from typing import List, Optional
from ai.gateway.llm_gateway import llm_gateway
from ai.prompts.manager import prompt_manager
from ai.prompts.renderer import prompt_renderer
from ai.schemas.analysis import ConfigAnalysisRequest, ConfigAnalysisResponse
from ai.security.sanitizer import sanitize_text
from ai.services.analysis_output import coerce_dict_list, coerce_str_list, parse_analysis_object

class ConfigAnalysisService:
    """Service handling AI Device Configuration Analysis."""
    async def analyze(
        self,
        req: ConfigAnalysisRequest,
        user_id: Optional[str] = None,
        tenant_id: Optional[str] = None,
        roles: Optional[List[str]] = None,
    ) -> ConfigAnalysisResponse:
        # Guarantee strict pre-sanitization of config text
        sanitized_config = sanitize_text(req.config_text)
        prompt_data = prompt_manager.get_prompt_by_code("CONFIG_EXPLAIN")
        if prompt_data:
            sys_prompt = prompt_data["system_prompt"]
            user_prompt = prompt_renderer.render(
                prompt_data["user_prompt_template"],
                { "vendor": req.vendor or "Generic",  "platform": req.platform or "Generic",  "config_text": sanitized_config}
            )
            p_id = prompt_data["id"]
            p_ver = prompt_data["version"]
        else:
            sys_prompt = (
                "You are an expert network architect. Analyze the device configuration text. "
                "Return a structured JSON object with keys: 'summary', 'routing_protocols', "
                "'security_risks', 'network_services', 'management_services', 'risk_items', 'recommendations'."
            )
            user_prompt = f"Vendor: {req.vendor}\nPlatform: {req.platform}\nConfig:\n{sanitized_config}"
            p_id = None
            p_ver = None
        messages = [ {"role": "system", "content": sys_prompt},  {"role": "user", "content": user_prompt}]
        res = await llm_gateway.chat(
            scene="config_explain",
            messages=messages,
            response_format={"type": "json_object"},
            prompt_id=p_id,
            prompt_version=p_ver,
            user_id=user_id,
            tenant_id=tenant_id,
            roles=roles,
        )
        content = res.get("content", "")
        parsed = parse_analysis_object(content)
        return ConfigAnalysisResponse(
            request_id=res["request_id"],
            summary=str(parsed.get("summary") or (content if content else "Configuration analysis completed.")),
            routing_protocols=coerce_str_list(parsed.get("routing_protocols")),
            security_risks=coerce_dict_list(parsed.get("security_risks"), text_key="description"),
            network_services=coerce_str_list(parsed.get("network_services")),
            management_services=coerce_str_list(parsed.get("management_services")),
            risk_items=coerce_dict_list(parsed.get("risk_items"), text_key="description"),
            recommendations=coerce_str_list(parsed.get("recommendations")),
        )
config_analysis_service = ConfigAnalysisService()

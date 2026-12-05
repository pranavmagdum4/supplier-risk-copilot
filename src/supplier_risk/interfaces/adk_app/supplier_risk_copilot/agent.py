"""The adk web app "supplier_risk_copilot". Run: adk web src/supplier_risk/interfaces/adk_app"""

from supplier_risk.interfaces.adk_app.coordinator import build_root_agent

root_agent = build_root_agent()

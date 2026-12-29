# 创建事件总线
from typing import Any,Callable

# # key:事件类型字符串；value:该事件下全部订阅回调函数列表
container:dict[str:list[Callable]] = {}

# 创建订阅者
def subscribe(event_type:str,callback:Callable[[Any],None]):
    # 判断是否在
    if not event_type in container:
        container[event_type] = []
    container[event_type].append(callback)

# 创建发布者
def publish(event_type:str,data:dict[str,Any]) -> None:
    if event_type not in container:
        return
    for call_able in container[event_type]:
        # 进行函数回调
        call_able(data)



# ---------------- 订阅回调函数定义 ----------------
def sms_notify_weather(data: dict[str, Any]) -> None:
    """订阅天气事件：发送短信通知"""
    print(f"[短信模块] 发送天气通知：城市={data['city']}，天气={data['condition']}")


def log_record_weather(data: dict[str, Any]) -> None:
    """订阅天气事件：记录天气日志"""
    print(f"[日志模块] 记录天气日志：{data}")


def news_handle_tech(data: dict[str, Any]) -> None:
    """订阅科技事件：处理科技新闻消息"""
    print(f"[新闻模块] 收到科技资讯：{data['title']}")


# ---------------- 1. 注册订阅：订阅必须在发布之前完成 ----------------
subscribe("weather", sms_notify_weather)
subscribe("weather", log_record_weather)
subscribe("tech", news_handle_tech)

# ---------------- 2. 发布事件，广播业务数据 ----------------
print("--- 发布 weather 天气变更事件 ---")
publish("weather", data={"city": "北京", "condition": "大雨"})

print("\n--- 发布 tech 科技资讯事件 ---")
publish("tech", data={"title": "新一代大模型正式发布"})
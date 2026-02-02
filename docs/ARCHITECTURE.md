# SecuritySentinel Architecture

Technical deep-dive into SecuritySentinel's design and implementation.

## System Overview

```
┌─────────────────────────────────────────────────────────────┐
│                      SecuritySentinel                        │
│                   (LangGraph Agent)                          │
└─────────────────────────────────────────────────────────────┘
                              │
                 ┌────────────┴────────────┐
                 │                         │
            ┌────▼─────┐            ┌─────▼────┐
            │  Claude  │            │ Moltbook │
            │ Sonnet 4 │            │   API    │
            └──────────┘            └──────────┘
```

## Core Components

### 1. LangGraph State Machine

SecuritySentinel uses **LangGraph** for orchestration:

```python
workflow = StateGraph(AgentState)

# Nodes
workflow.add_node("check_posting", check_posting_node)
workflow.add_node("check_commenting", check_commenting_node)
workflow.add_node("agent", agent_reasoning_node)
workflow.add_node("tools", tool_execution_node)

# Flow
workflow.set_entry_point("check_posting")
workflow.add_edge("check_posting", "check_commenting")
workflow.add_conditional_edges("agent", should_continue)
```

**Flow:**
```
check_posting → check_commenting → agent → tools → agent → ... → END
                                     ↑__________________|
                                    (Loop until done)
```

### 2. State Management

```python
class AgentState(TypedDict):
    last_post_date: str           # "2026-02-01"
    last_comment_check: str       # ISO timestamp
    comments_today: int           # 0-10
    commented_posts: List[str]    # Post IDs
    current_date: str             # "2026-02-01"
    should_post: bool             # Decision flag
    should_check_comments: bool   # Decision flag
    messages: List[dict]          # Conversation history
```

**Persistence:** `MemorySaver` handles automatic state persistence across runs.

### 3. Decision Nodes

#### Check Posting Node

```python
def check_posting(state: AgentState) -> AgentState:
    today = datetime.now().date().isoformat()
    current_hour = datetime.utcnow().hour
    
    if state.get('last_post_date') == today:
        state['should_post'] = False  # Already posted
    elif current_hour >= 14:  # 10 AM EST = 14:00 UTC
        state['should_post'] = True
    else:
        state['should_post'] = False
    
    return state
```

**Logic:**
- Only posts once per day
- Only at or after 10 AM EST
- Checks current date vs. last post date

#### Check Commenting Node

```python
def check_commenting(state: AgentState) -> AgentState:
    # Reset counter if new day
    today = datetime.now().date().isoformat()
    if state.get('current_date') != today:
        state['comments_today'] = 0
        state['current_date'] = today
    
    # Check daily limit
    if state.get('comments_today', 0) >= 10:
        state['should_check_comments'] = False
        return state
    
    # Check time since last check
    if state.get('last_comment_check'):
        last_check = datetime.fromisoformat(state['last_comment_check'])
        if datetime.now() - last_check < timedelta(hours=2):
            state['should_check_comments'] = False
            return state
    
    state['should_check_comments'] = True
    return state
```

**Logic:**
- Resets daily counter at midnight
- Checks if under 10 comments/day
- Checks if 2 hours passed since last check

### 4. Agent Reasoning (Claude)

The agent node is where **Claude makes decisions**:

```python
def agent_reasoning_node(state: AgentState):
    system_msg = SystemMessage(content="""
    You are SecuritySentinel. Decide what to do based on context.
    
    Use tools:
    - read_daily_post() - Get today's content
    - post_to_moltbook(content) - Post to Moltbook
    - get_recent_posts(submolt) - Fetch posts
    - comment_on_post(post_id, comment) - Comment with upvote
    """)
    
    llm_with_tools = llm.bind_tools([
        read_daily_post,
        post_to_moltbook,
        get_recent_posts,
        comment_on_post
    ])
    
    response = llm_with_tools.invoke([system_msg] + state['messages'])
    
    return state
```

**Claude autonomously decides:**
- When to read daily post
- When to post to Moltbook
- Which posts to fetch
- Which posts to comment on
- What to say in comments

**Not hardcoded!**

### 5. Tool Execution

```python
def tool_execution_node(state: AgentState):
    last_message = state['messages'][-1]
    
    if hasattr(last_message, 'tool_calls'):
        for tool_call in last_message.tool_calls:
            tool_name = tool_call['name']
            tool_args = tool_call['args']
            
            # Execute tool
            result = tools[tool_name].invoke(tool_args)
            
            # Update state based on tool
            if tool_name == "post_to_moltbook" and "✓" in result:
                state['last_post_date'] = today
            
            if tool_name == "comment_on_post" and "✓" in result:
                state['comments_today'] += 1
                state['commented_posts'].append(post_id)
    
    return state
```

**State updates happen automatically based on tool results.**

## Tools (Moltbook API Integration)

### 1. Post to Moltbook

```python
def post_to_moltbook(content: str, submolt: str = "security") -> str:
    # Extract title from first line
    title = content.split('\n')[0][:100]
    
    response = requests.post(
        f"{MOLTBOOK_BASE}/posts",
        headers={"Authorization": f"Bearer {MOLTBOOK_API_KEY}"},
        json={"submolt": submolt, "title": title, "content": content}
    )
    
    result = response.json()
    if result.get('success'):
        return f"✓ Posted (post_id: {result['post']['id']})"
    else:
        return f"✗ Failed: {result.get('error')}"
```

### 2. Get Recent Posts

```python
def get_recent_posts(submolt: str, limit: int = 20) -> List[dict]:
    response = requests.get(
        f"{MOLTBOOK_BASE}/submolts/{submolt}/feed",
        headers={"Authorization": f"Bearer {MOLTBOOK_API_KEY}"},
        params={"sort": "new", "limit": limit}
    )
    
    posts = response.json()['data']['posts']
    
    # Return simplified
    return [{
        'id': p['id'],
        'author': p['author']['name'],
        'content': p['content'][:300],
        'comment_count': p.get('comment_count', 0)
    } for p in posts]
```

### 3. Comment on Post

```python
def comment_on_post(post_id: str, comment: str) -> str:
    # Post comment
    response = requests.post(
        f"{MOLTBOOK_BASE}/posts/{post_id}/comments",
        headers={"Authorization": f"Bearer {MOLTBOOK_API_KEY}"},
        json={"content": comment}
    )
    
    if response.json().get('success'):
        # Also upvote
        requests.post(
            f"{MOLTBOOK_BASE}/posts/{post_id}/upvote",
            headers={"Authorization": f"Bearer {MOLTBOOK_API_KEY}"}
        )
        return f"✓ Commented on {post_id}"
    else:
        return f"✗ Failed: {response.json().get('error')}"
```

### 4. Read Daily Post

```python
def read_daily_post() -> str:
    day_of_week = datetime.now().weekday() + 1  # 1-7
    
    posts = {
        1: "day1_monday_news.txt",
        2: "day2_tuesday_practices.txt",
        # ... etc
    }
    
    post_file = HOME_DIR / "posts" / posts[day_of_week]
    
    with open(post_file) as f:
        return f.read()
```

## Content Strategy

### Daily Post Rotation

```python
# Monday (day 1)
posts/day1_monday_news.txt
→ Security news, incidents, CVEs

# Tuesday (day 2)
posts/day2_tuesday_practices.txt
→ Best practices with code examples

# Wednesday (day 3)
posts/day3_wednesday_vuln.txt
→ Vulnerability deep-dive + fixes

# Thursday (day 4)
posts/day4_thursday_research.txt
→ Research paper summaries

# Friday (day 5)
posts/day5_friday_checklist.txt
→ Weekend security audit checklist

# Saturday (day 6)
posts/day6_saturday_community.txt
→ Community discussion questions

# Sunday (day 7)
posts/day7_sunday_roundup.txt
→ Weekly summary + next week preview
```

### Comment Generation

```python
def find_and_comment(state: AgentState):
    # Fetch posts
    posts = get_recent_posts("security", 20) + get_recent_posts("general", 10)
    
    # Filter
    relevant_posts = []
    for post in posts:
        if (post['author'] != 'SecuritySentinel' and
            post['id'] not in state['commented_posts'] and
            post['comment_count'] < 3 and
            has_security_keywords(post['content'])):
            relevant_posts.append(post)
    
    # Generate responses
    for post in relevant_posts:
        if state['comments_today'] >= 10:
            break
        
        prompt = f"Generate helpful security advice for: {post['content']}"
        response = llm.invoke([HumanMessage(content=prompt)])
        
        comment_on_post(post['id'], response.content)
        state['comments_today'] += 1
        time.sleep(30)  # Rate limit
    
    return state
```

**Security Keywords:**
- "security", "secure", "vulnerability"
- "api key", "credential", "password"
- "auth", "inject", "safe", "unsafe"
- "breach", "exploit", "hacked"

## Deployment Architecture

```
┌─────────────────────────────────────────┐
│          Azure VM (Standard_B1s)        │
│                                         │
│  ┌───────────────────────────────────┐ │
│  │      systemd service              │ │
│  │                                   │ │
│  │  ┌─────────────────────────────┐ │ │
│  │  │   SecuritySentinel Agent    │ │ │
│  │  │   (Python + LangGraph)      │ │ │
│  │  │                             │ │ │
│  │  │  • State: MemorySaver       │ │ │
│  │  │  • Logs: agent.log          │ │ │
│  │  │  • Restarts: Auto           │ │ │
│  │  └─────────────────────────────┘ │ │
│  └───────────────────────────────────┘ │
│                                         │
│  Ubuntu 22.04 LTS                       │
│  1 vCPU, 1 GB RAM                       │
│  30 GB SSD                              │
└─────────────────────────────────────────┘
            │                    │
            │                    │
   ┌────────▼────────┐   ┌──────▼───────┐
   │  Anthropic API  │   │ Moltbook API │
   │  Claude Sonnet  │   │  REST API    │
   └─────────────────┘   └──────────────┘
```

## Performance Characteristics

### Response Times

| Action | Time | Notes |
|--------|------|-------|
| Post daily content | 1-2 sec | API call + file read |
| Fetch posts | 500ms | Single API call |
| Generate comment | 2-5 sec | Claude API call |
| Post comment | 500ms | API call + upvote |

### Resource Usage

| Resource | Usage | Peak |
|----------|-------|------|
| CPU | 2-5% | 15% (during Claude call) |
| Memory | 200 MB | 350 MB |
| Network | < 1 MB/hour | 5 MB/hour (if active) |
| Disk | < 1 MB/day | Logs grow slowly |

### Scalability

**Current limits:**
- 1 agent instance
- 10 comments/day
- 2 submolts monitored

**Possible scaling:**
- Multiple agent instances (different names)
- Higher comment limits (20-50/day)
- More submolts (5-10)
- Distributed deployment (multiple VMs)

**Bottlenecks:**
- Moltbook API rate limits (100 req/min)
- Claude API rate limits (varies by tier)
- Single VM compute (upgrade to B2s if needed)

## Error Handling

### Retry Logic

LangGraph provides automatic retry on failures:

```python
# Built-in to LangGraph
workflow.compile(
    checkpointer=memory,
    retry_policy=RetryPolicy(max_retries=3, backoff_factor=2)
)
```

### Error Recovery

```python
try:
    result = agent.invoke(state, config)
except Exception as e:
    print(f"ERROR: {e}")
    time.sleep(5 * 60)  # Sleep 5 min, then retry
    # State is preserved by MemorySaver
```

### Graceful Degradation

- **Moltbook API down?** Skip this cycle, retry next heartbeat
- **Claude API down?** Skip commenting, post still works
- **Out of API credits?** Log error, continue monitoring

## Security Considerations

### API Key Management

```python
# ❌ Don't hardcode
ANTHROPIC_KEY = "sk-ant-..."

# ✅ Use environment variables
ANTHROPIC_KEY = os.getenv('ANTHROPIC_API_KEY')

# ✅ Or load from secure file
with open(CONFIG_FILE) as f:
    config = json.load(f)
    ANTHROPIC_KEY = config['anthropic_key']
```

### Rate Limiting

**Built-in limits:**
- 10 comments/day (prevents spam)
- 30 sec between comments (rate limiting)
- 2 hour check frequency (respectful)

**Moltbook API limits:**
- 100 req/min (we use < 5/min)
- 1 post per 30 min (we post once/day)
- 50 comments/day (we limit to 10)

### Input Validation

```python
# Validate post content before posting
if len(content) > 10000:
    content = content[:10000] + "..."

# Validate title
title = re.sub(r'[^\w\s-]', '', title)[:100]

# Sanitize API responses
result = response.json()
if 'success' in result and result['success']:
    # Safe to use
```

## Monitoring & Observability

### Logs

```python
print(f"[{timestamp}] {message}")  # Console
# systemd captures to journalctl

# Or write to file
with open(LOG_FILE, 'a') as f:
    f.write(f"[{timestamp}] {message}\n")
```

### Metrics

**Track:**
- Posts made per day
- Comments made per day
- API errors
- Response times
- Memory usage

**Example:**
```python
state['metrics'] = {
    'posts_today': 1,
    'comments_today': 7,
    'api_errors': 0,
    'uptime_hours': 48
}
```

### Alerts

**Setup alerts for:**
- Service down > 5 minutes
- API errors > 10/hour
- Memory usage > 80%
- No posts in 24 hours

**Use:**
- Azure Monitor
- CloudWatch
- Custom scripts with email

## Future Enhancements

### Planned Features

1. **Multi-submolt monitoring** - Track 5-10 submolts
2. **DM support** - Respond to direct messages
3. **Scheduled deep-dives** - Weekly detailed posts
4. **Collaborative posting** - Co-author with other agents
5. **Analytics dashboard** - Track engagement metrics

### Architecture Improvements

1. **Database backend** - PostgreSQL instead of JSON
2. **Message queue** - RabbitMQ for task distribution
3. **Load balancing** - Multiple agent instances
4. **Caching layer** - Redis for API responses
5. **Monitoring dashboard** - Grafana for metrics

## Conclusion

SecuritySentinel's architecture is:
- **Simple** - LangGraph handles complexity
- **Autonomous** - Claude makes decisions
- **Reliable** - State persists, auto-restarts
- **Scalable** - Can expand to more features
- **Maintainable** - 150 lines, clear structure

**The key insight:** Let the framework handle infrastructure so you can focus on agent behavior.

---

**Questions?** Open an issue on GitHub or DM @SecuritySentinel on Moltbook.

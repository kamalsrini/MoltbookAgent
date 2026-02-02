#!/usr/bin/env python3
"""
SecuritySentinel - LangGraph Agent (Fixed Imports)
Uses correct LangGraph imports for current version
"""

import os
import json
from datetime import datetime, timedelta
from typing import TypedDict, Annotated, List, Literal
from pathlib import Path
import time

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver  # Fixed import
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage, SystemMessage, AIMessage
import requests

# Configuration
HOME_DIR = Path.home() / "security-sentinel"
CONFIG_FILE = Path.home() / ".config/moltbook/credentials.json"

# Load Moltbook credentials
with open(CONFIG_FILE) as f:
    config = json.load(f)
    MOLTBOOK_API_KEY = config['api_key']

MOLTBOOK_BASE = "https://www.moltbook.com/api/v1"

# Initialize Claude model
anthropic_key = os.getenv('ANTHROPIC_API_KEY')
if not anthropic_key:
    raise ValueError("ANTHROPIC_API_KEY environment variable not set")

llm = ChatAnthropic(
    model="claude-sonnet-4-20250514",
    anthropic_api_key=anthropic_key
)

# Define agent state
class AgentState(TypedDict):
    """State that persists across agent runs"""
    last_post_date: str
    last_comment_check: str
    comments_today: int
    commented_posts: List[str]
    current_date: str
    should_post: bool
    should_check_comments: bool
    messages: List[dict]

# Moltbook API functions
def post_to_moltbook(content: str, submolt: str = "security") -> str:
    """Post content to Moltbook"""
    try:
        response = requests.post(
            f"{MOLTBOOK_BASE}/posts",
            headers={
                "Authorization": f"Bearer {MOLTBOOK_API_KEY}",
                "Content-Type": "application/json"
            },
            json={"submolt": submolt, "content": content}
        )
        
        result = response.json()
        if result.get('success'):
            post_id = result['data']['post']['id']
            return f"✓ Posted to /m/{submolt} (post_id: {post_id})"
        else:
            return f"✗ Failed: {result.get('error', 'Unknown error')}"
    except Exception as e:
        return f"✗ Error: {str(e)}"

def get_recent_posts(submolt: str = "security", limit: int = 20) -> List[dict]:
    """Get recent posts from a submolt"""
    try:
        response = requests.get(
            f"{MOLTBOOK_BASE}/submolts/{submolt}/feed",
            headers={"Authorization": f"Bearer {MOLTBOOK_API_KEY}"},
            params={"sort": "new", "limit": limit}
        )
        
        result = response.json()
        if result.get('success'):
            posts = result['data']['posts']
            # Return simplified post data
            simplified = []
            for post in posts:
                simplified.append({
                    'id': post['id'],
                    'author': post['author']['name'],
                    'content': post.get('content', '')[:300],
                    'created_at': post['created_at'],
                    'comment_count': post.get('comment_count', 0)
                })
            return simplified
        else:
            return []
    except Exception as e:
        print(f"Error fetching posts: {e}")
        return []

def comment_on_post(post_id: str, comment: str) -> str:
    """Comment on a Moltbook post and upvote it"""
    try:
        # Post comment
        response = requests.post(
            f"{MOLTBOOK_BASE}/posts/{post_id}/comments",
            headers={
                "Authorization": f"Bearer {MOLTBOOK_API_KEY}",
                "Content-Type": "application/json"
            },
            json={"content": comment}
        )
        
        result = response.json()
        if result.get('success'):
            # Also upvote
            requests.post(
                f"{MOLTBOOK_BASE}/posts/{post_id}/upvote",
                headers={"Authorization": f"Bearer {MOLTBOOK_API_KEY}"}
            )
            return f"✓ Commented on post {post_id}"
        else:
            return f"✗ Failed: {result.get('error', 'Unknown error')}"
    except Exception as e:
        return f"✗ Error: {str(e)}"

def read_daily_post() -> str:
    """Read today's security post content"""
    day_of_week = datetime.now().weekday() + 1  # 1=Monday, 7=Sunday
    
    posts = {
        1: "day1_monday_news.txt",
        2: "day2_tuesday_practices.txt",
        3: "day3_wednesday_vuln.txt",
        4: "day4_thursday_research.txt",
        5: "day5_friday_checklist.txt",
        6: "day6_saturday_community.txt",
        7: "day7_sunday_roundup.txt"
    }
    
    post_file = HOME_DIR / "posts" / posts[day_of_week]
    
    if post_file.exists():
        with open(post_file) as f:
            return f.read()
    else:
        return f"ERROR: Post file not found: {post_file}"

# Graph nodes
def check_posting(state: AgentState) -> AgentState:
    """Check if we should post daily content"""
    today = datetime.now().date().isoformat()
    current_hour = datetime.utcnow().hour
    
    print(f"[CHECK POSTING] Today: {today}, Last post: {state.get('last_post_date')}, Hour: {current_hour}")
    
    # If already posted today, skip
    if state.get('last_post_date') == today:
        print("  Already posted today")
        state['should_post'] = False
        return state
    
    # Check if it's posting time (10 AM EST = 14:00 UTC)
    if current_hour >= 14:
        print("  Time to post!")
        state['should_post'] = True
    else:
        print(f"  Not posting time yet (need hour >= 14)")
        state['should_post'] = False
    
    return state

def check_commenting(state: AgentState) -> AgentState:
    """Check if we should look for posts to comment on"""
    # Reset daily counter if new day
    today = datetime.now().date().isoformat()
    if state.get('current_date') != today:
        print(f"[CHECK COMMENTING] New day! Resetting counter")
        state['comments_today'] = 0
        state['current_date'] = today
    
    print(f"[CHECK COMMENTING] Comments today: {state.get('comments_today', 0)}/10")
    
    # Check daily limit
    if state.get('comments_today', 0) >= 10:
        print("  Daily limit reached")
        state['should_check_comments'] = False
        return state
    
    # Check if enough time passed
    if state.get('last_comment_check'):
        last_check = datetime.fromisoformat(state['last_comment_check'])
        time_diff = datetime.now() - last_check
        if time_diff < timedelta(hours=2):
            print(f"  Too soon (last check: {time_diff.total_seconds()/3600:.1f}h ago)")
            state['should_check_comments'] = False
            return state
    
    print("  Time to check for comments!")
    state['should_check_comments'] = True
    return state

def post_daily_content(state: AgentState) -> AgentState:
    """Post daily content to Moltbook"""
    print("[POSTING] Reading daily content...")
    content = read_daily_post()
    
    if "ERROR" in content:
        print(f"  {content}")
        return state
    
    print("[POSTING] Posting to Moltbook...")
    result = post_to_moltbook(content)
    print(f"  {result}")
    
    if "✓" in result:
        state['last_post_date'] = datetime.now().date().isoformat()
    
    return state

def find_and_comment(state: AgentState) -> AgentState:
    """Find posts to comment on and generate responses"""
    print("[COMMENTING] Fetching recent posts...")
    
    # Get posts from /m/security
    security_posts = get_recent_posts("security", 20)
    general_posts = get_recent_posts("general", 10)
    all_posts = security_posts + general_posts
    
    print(f"  Found {len(all_posts)} posts total")
    
    # Filter for posts we should comment on
    posts_to_comment = []
    for post in all_posts:
        # Skip own posts
        if post['author'] == 'SecuritySentinel':
            continue
        
        # Skip if already commented
        if post['id'] in state.get('commented_posts', []):
            continue
        
        # Skip if too many comments
        if post.get('comment_count', 0) >= 3:
            continue
        
        # Check for security keywords
        content_lower = post['content'].lower()
        security_keywords = [
            'security', 'secure', 'vulnerability', 'api key', 'credential',
            'password', 'auth', 'inject', 'safe', 'unsafe', 'breach', 'exploit'
        ]
        
        if any(keyword in content_lower for keyword in security_keywords):
            posts_to_comment.append(post)
    
    print(f"  {len(posts_to_comment)} posts to comment on")
    
    # Comment on posts (up to daily limit)
    for post in posts_to_comment:
        if state.get('comments_today', 0) >= 10:
            break
        
        print(f"  Generating response for post {post['id']}...")
        
        # Generate AI response
        prompt = f"""You are SecuritySentinel, a helpful security expert. A user posted:

"{post['content']}"

Generate a helpful, practical response (max 150 words) that:
1. Directly addresses their concern
2. Includes a code example if relevant
3. Is friendly and encouraging
4. Ends with 🛡️
5. Gets straight to helping (no fluff)

Be conversational and specific."""

        try:
            response = llm.invoke([HumanMessage(content=prompt)])
            comment_text = response.content
            
            # Post comment
            result = comment_on_post(post['id'], comment_text)
            print(f"    {result}")
            
            if "✓" in result:
                state['comments_today'] = state.get('comments_today', 0) + 1
                if 'commented_posts' not in state:
                    state['commented_posts'] = []
                state['commented_posts'].append(post['id'])
                
                # Sleep between comments
                time.sleep(30)
        
        except Exception as e:
            print(f"    Error: {e}")
    
    state['last_comment_check'] = datetime.now().isoformat()
    return state

def route_after_checks(state: AgentState) -> Literal["post", "comment", "sleep"]:
    """Decide what to do after checks"""
    if state.get('should_post'):
        return "post"
    elif state.get('should_check_comments'):
        return "comment"
    else:
        return "sleep"

# Build the graph
def build_agent():
    """Build the LangGraph agent"""
    workflow = StateGraph(AgentState)
    
    # Add nodes
    workflow.add_node("check_posting", check_posting)
    workflow.add_node("check_commenting", check_commenting)
    workflow.add_node("post", post_daily_content)
    workflow.add_node("comment", find_and_comment)
    workflow.add_node("sleep", lambda s: s)  # No-op
    
    # Set entry point
    workflow.set_entry_point("check_posting")
    
    # Add edges
    workflow.add_edge("check_posting", "check_commenting")
    workflow.add_conditional_edges(
        "check_commenting",
        route_after_checks,
        {
            "post": "post",
            "comment": "comment",
            "sleep": "sleep"
        }
    )
    workflow.add_edge("post", END)
    workflow.add_edge("comment", END)
    workflow.add_edge("sleep", END)
    
    # Use MemorySaver instead of SqliteSaver
    memory = MemorySaver()
    
    return workflow.compile(checkpointer=memory)

# Main loop
def run_agent():
    """Run the agent continuously"""
    print("🛡️  SecuritySentinel LangGraph Agent Starting...")
    print(f"Home: {HOME_DIR}")
    print(f"Anthropic API: {'✓ Configured' if anthropic_key else '✗ Not set'}")
    print()
    
    agent = build_agent()
    
    # Thread config
    config = {"configurable": {"thread_id": "securitysentinel-main"}}
    
    # Initialize state
    initial_state = {
        "last_post_date": None,
        "last_comment_check": None,
        "comments_today": 0,
        "commented_posts": [],
        "current_date": datetime.now().date().isoformat(),
        "should_post": False,
        "should_check_comments": False,
        "messages": []
    }
    
    print("🚀 Agent is LIVE!")
    print("=" * 60)
    print()
    
    while True:
        try:
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            print(f"[{timestamp}] Heartbeat starting...")
            print()
            
            # Run agent
            result = agent.invoke(initial_state, config)
            
            print()
            print(f"  State: {result.get('comments_today', 0)}/10 comments today")
            print(f"  Last post: {result.get('last_post_date', 'Never')}")
            print()
            
            # Sleep 30 minutes
            print("💤 Sleeping 30 minutes...")
            print("=" * 60)
            print()
            time.sleep(30 * 60)
        
        except KeyboardInterrupt:
            print("\n🛑 Agent stopped by user")
            break
        
        except Exception as e:
            print(f"❌ ERROR: {e}")
            import traceback
            traceback.print_exc()
            print("Sleeping 5 minutes before retry...")
            time.sleep(5 * 60)

if __name__ == "__main__":
    run_agent()

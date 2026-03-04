import json
import os
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

def log_token_event(event_type: str, message: str):
    """Appends an event to token_history.json safely."""
    file_name = "token_history.json"
    
    log_entry = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "event": event_type,
        "message": message
    }
    
    history = []
    
    # Read existing history if the file exists
    if os.path.exists(file_name):
        try:
            with open(file_name, "r", encoding="utf-8") as f:
                history = json.load(f)
        except (json.JSONDecodeError, IOError):
            # If the file is corrupted or empty, start fresh
            history = []
            
    # Keep only the last 100 entries so the file doesn't grow infinitely
    history.append(log_entry)
    if len(history) > 100:
        history = history[-100:]
        
    # Write the updated history back to the file
    try:
        with open(file_name, "w", encoding="utf-8") as f:
            json.dump(history, f, indent=4)
    except IOError as e:
        logger.error(f"Failed to write to token history file: {e}")
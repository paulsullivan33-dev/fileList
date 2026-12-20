import os
import urllib.parse
import html
from styles import CSS_JS

def register(app, DIRECTORIES):
    """
    Registers the move and copy selection routes to the Flask app.
    """

    def render_selector_page(action_type, src_dir, src_path, src_name):
        """
        A helper function to render the HTML for both Move and Copy operations.
        action_type: 'move' or 'copy'
        """
        # Determine route and title based on action
        is_move = action_type == "move"
        action_endpoint = "move_do" if is_move else "copy_do"
        display_title = "Move Item" if is_move else "Copy Item"

        html_out = CSS_JS

        # Header Section
        html_out += f"""
        <div class='header'>
            <span style='color:white;'>{display_title}</span>
            <span class='dark-toggle' onclick='toggleDarkMode()'>Dark Mode</span>
        </div>
        """

        # Action Box Section
        html_out += "<div class='action-box'>"
        html_out += "<div class='action-title'>Select destination folder</div>"

        # Iterate through the registered base directories
        for i, (root, _) in enumerate(DIRECTORIES):
            short_root_name = os.path.basename(root.rstrip("/"))
            html_out += f"<h3>{html.escape(short_root_name)}</h3>"

            # Traverse subdirectories
            for dirpath, _, _ in os.walk(root):
                rel = os.path.relpath(dirpath, root)
                # If rel is '.', it means the current root folder itself
                rel_display = "" if rel == "." else rel

                # Construct the destination link
                # We use urllib.parse.quote to ensure paths with spaces/special chars work
                link = (
                    f"/{action_endpoint}?src_dir={src_dir}"
                    f"&src_path={urllib.parse.quote(src_path)}"
                    f"&src_name={urllib.parse.quote(src_name)}"
                    f"&dest_dir={i}"
                    f"&dest_path={urllib.parse.quote(rel_display)}"
                )

                # Use '/' for the root of a directory for better UX
                link_text = html.escape(rel_display) if rel_display else "/"
                html_out += f"<a href='{link}'>{link_text}</a><br>"

        html_out += "</div>"
        return html_out

    @app.route("/move2")
    def move():
        req = __import__("flask").request
        return render_selector_page(
            action_type="move",
            src_dir=int(req.args.get("src_dir")),
            src_path=req.args.get("src_path", ""),
            src_name=req.args.get("src_name", "")
        )

    @app.route("/copy2")
    def copy():
        req = __import__("flask").request
        return render_selector_page(
            action_type="copy",
            src_dir=int(req.args.get("src_dir")),
            src_path=req.args.get("src_path", ""),
            src_name=req.args.get("src_name", "")
        )

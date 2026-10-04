import os
from pathlib import Path

def get_file_extension(filename: str) -> str:
    """Get file extension."""
    ext = os.path.splitext(filename)[1]
    return ext if ext else ""

def detect_language(path: str) -> str:
    """Detect file language from extension."""
    ext = get_file_extension(path).lower()
    languages = {
        '.py': 'python',
        '.js': 'javascript',
        '.jsx': 'javascript',
        '.ts': 'typescript',
        '.tsx': 'typescript',
        '.json': 'json',
        '.html': 'html',
        '.css': 'css',
        '.md': 'markdown',
        '.yml': 'yaml',
        '.yaml': 'yaml',
        '.sh': 'shell',
        '.bash': 'shell',
        '.sql': 'sql',
        '.go': 'go',
        '.rs': 'rust',
        '.java': 'java',
        '.c': 'c',
        '.cpp': 'cpp',
        '.h': 'c',
        '.hpp': 'cpp',
        '.rb': 'ruby',
        '.php': 'php',
        '.txt': 'text',
    }
    return languages.get(ext, 'text')

def detect_project_type(path: str) -> str:
    """Detect project type from files."""
    p = Path(path)

    if (p / 'package.json').exists():
        return 'Node.js'
    elif (p / 'requirements.txt').exists() or (p / 'pyproject.toml').exists():
        return 'Python'
    elif (p / 'go.mod').exists():
        return 'Go'
    elif (p / 'Cargo.toml').exists():
        return 'Rust'
    elif (p / 'pom.xml').exists():
        return 'Java/Maven'
    elif (p / 'build.gradle').exists():
        return 'Java/Gradle'
    elif (p / '.csproj').exists():
        return 'C#/.NET'
    else:
        return 'Unknown'

def generate_diff(original: str, modified: str, filename: str) -> str:
    """Generate a unified diff between original and modified content."""
    import difflib

    original_lines = original.splitlines(keepends=True)
    modified_lines = modified.splitlines(keepends=True)

    diff = difflib.unified_diff(
        original_lines,
        modified_lines,
        fromfile=f"a/{os.path.basename(filename)}",
        tofile=f"b/{os.path.basename(filename)}",
        lineterm=""
    )

    return ''.join(diff)

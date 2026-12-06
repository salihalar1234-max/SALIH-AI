from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any


GODOT_2D_FILES: dict[str, str] = {
    "project.godot": '''; SALIH AI - Godot 4 2D starter project
; Open this folder in Godot 4.x and press F6/F5 to run.
config_version=5

[application]
config/name="SALIH AI 2D Adventure"
run/main_scene="res://scenes/main.tscn"

[display]
window/size/viewport_width=960
window/size/viewport_height=540
window/stretch/mode="canvas_items"
window/stretch/aspect="keep"

[physics]
2d/default_gravity=980.0

[rendering]
renderer/rendering_method="gl_compatibility"
renderer/rendering_method.mobile="gl_compatibility"
environment/defaults/default_clear_color=Color(0.035, 0.055, 0.11, 1)
''',
    "scenes/main.tscn": '''[gd_scene load_steps=5 format=3]

[ext_resource type="Script" path="res://scripts/player.gd" id="1_player"]
[ext_resource type="Script" path="res://scripts/game_manager.gd" id="2_game_manager"]
[sub_resource type="RectangleShape2D" id="RectangleShape2D_floor"]
size = Vector2(960, 40)
[sub_resource type="RectangleShape2D" id="RectangleShape2D_player"]
size = Vector2(28, 42)

[node name="Main" type="Node2D"]
script = ExtResource("2_game_manager")

[node name="Floor" type="StaticBody2D" parent="."]
position = Vector2(480, 440)

[node name="CollisionShape2D" type="CollisionShape2D" parent="Floor"]
shape = SubResource("RectangleShape2D_floor")

[node name="Player" type="CharacterBody2D" parent="."]
position = Vector2(110, 360)
script = ExtResource("1_player")

[node name="CollisionShape2D" type="CollisionShape2D" parent="Player"]
shape = SubResource("RectangleShape2D_player")

[node name="Visual" type="Polygon2D" parent="Player"]
polygon = PackedVector2Array(-14, -21, 14, -21, 14, 21, -14, 21)
color = Color(0.31, 0.88, 0.78, 1)

[node name="Camera2D" type="Camera2D" parent="Player"]
position = Vector2(0, -40)
zoom = Vector2(1, 1)
enabled = true

[node name="HUD" type="CanvasLayer" parent="."]

[node name="Title" type="Label" parent="HUD"]
offset_left = 20.0
offset_top = 18.0
offset_right = 940.0
offset_bottom = 48.0
theme_override_colors/font_color = Color(0.9, 0.94, 1, 1)
theme_override_font_sizes/font_size = 20
text = "SALIH AI · 2D Adventure | Move: Arrows / A-D · Jump: Space"
''',
    "scripts/player.gd": '''extends CharacterBody2D

@export var move_speed: float = 300.0
@export var jump_velocity: float = -470.0

var gravity: float = float(ProjectSettings.get_setting("physics/2d/default_gravity"))


func _physics_process(delta: float) -> void:
    var direction := Input.get_axis("ui_left", "ui_right")
    velocity.x = direction * move_speed

    if not is_on_floor():
        velocity.y += gravity * delta
    elif Input.is_action_just_pressed("ui_accept"):
        velocity.y = jump_velocity

    move_and_slide()
''',
    "scripts/game_manager.gd": '''extends Node2D


func _ready() -> void:
    print("SALIH AI 2D starter is ready")
''',
    "README_AR.md": '''# SALIH AI — قالب Godot 2D

مشروع بداية للعبة منصات ثنائية الأبعاد باستخدام Godot 4.x وGDScript.

## التشغيل
1. ثبّت محرر Godot 4 من الموقع الرسمي.
2. افتح Godot واختر Import.
3. حدّد ملف `project.godot` داخل هذا المجلد.
4. افتح المشروع واضغط F6 لتشغيل المشهد الحالي أو F5 لتشغيل المشروع.

## التحكم
- الحركة يميناً ويساراً: الأسهم أو أزرار الاتجاه الافتراضية.
- القفز: Space أو زر `ui_accept` الافتراضي.

## البنية
- `project.godot`: إعدادات المشروع والمشهد الرئيسي.
- `scenes/main.tscn`: مشهد البداية والأرضية واللاعب وواجهة الإرشادات.
- `scripts/player.gd`: حركة اللاعب والقفز.
- `scripts/game_manager.gd`: نقطة بدء منطق اللعبة.

هذا قالب تأسيسي خفيف؛ لا يحتوي رسومات أو أصوات خارجية. فحص SALIH AI يتحقق من الملفات والمراجع ولا يغني عن تشغيل المشروع داخل Godot.
''',
    ".gitignore": '''.godot/\n.import/\nexport.cfg\nexport_presets.cfg\n*.tmp\n''',
}


GODOT_3D_FILES: dict[str, str] = {
    "project.godot": '''; SALIH AI - Godot 4 3D starter project
config_version=5

[application]
config/name="SALIH AI 3D Explorer"
run/main_scene="res://scenes/main.tscn"

[display]
window/size/viewport_width=1024
window/size/viewport_height=640
window/stretch/mode="canvas_items"

[physics]
3d/default_gravity=9.8

[rendering]
renderer/rendering_method="gl_compatibility"
renderer/rendering_method.mobile="gl_compatibility"
environment/defaults/default_clear_color=Color(0.035, 0.055, 0.11, 1)
''',
    "scenes/main.tscn": '''[gd_scene load_steps=6 format=3]

[ext_resource type="Script" path="res://scripts/player.gd" id="1_player"]
[sub_resource type="BoxMesh" id="BoxMesh_floor"]
size = Vector3(30, 1, 30)
[sub_resource type="BoxShape3D" id="BoxShape3D_floor"]
size = Vector3(30, 1, 30)
[sub_resource type="CapsuleMesh" id="CapsuleMesh_player"]
radius = 0.45
height = 1.8
[sub_resource type="CapsuleShape3D" id="CapsuleShape3D_player"]
radius = 0.45
height = 1.8

[node name="Main" type="Node3D"]

[node name="Sun" type="DirectionalLight3D" parent="."]
rotation_degrees = Vector3(-48, -32, 0)
light_energy = 1.25
shadow_enabled = true

[node name="Floor" type="StaticBody3D" parent="."]
position = Vector3(0, -0.5, 0)

[node name="FloorMesh" type="MeshInstance3D" parent="Floor"]
mesh = SubResource("BoxMesh_floor")

[node name="FloorCollision" type="CollisionShape3D" parent="Floor"]
shape = SubResource("BoxShape3D_floor")

[node name="Player" type="CharacterBody3D" parent="."]
position = Vector3(0, 1.2, 0)
script = ExtResource("1_player")

[node name="Body" type="MeshInstance3D" parent="Player"]
mesh = SubResource("CapsuleMesh_player")

[node name="CollisionShape3D" type="CollisionShape3D" parent="Player"]
shape = SubResource("CapsuleShape3D_player")

[node name="CameraPivot" type="Node3D" parent="Player"]
position = Vector3(0, 2.1, 6.5)

[node name="Camera3D" type="Camera3D" parent="Player/CameraPivot"]
rotation_degrees = Vector3(-12, 0, 0)
current = true
''',
    "scripts/player.gd": '''extends CharacterBody3D

@export var move_speed: float = 6.0
@export var jump_velocity: float = 5.0

var gravity: float = float(ProjectSettings.get_setting("physics/3d/default_gravity"))


func _physics_process(delta: float) -> void:
    var input_direction := Input.get_vector("ui_left", "ui_right", "ui_up", "ui_down")
    var direction := Vector3(input_direction.x, 0.0, input_direction.y).normalized()

    velocity.x = direction.x * move_speed
    velocity.z = direction.z * move_speed

    if not is_on_floor():
        velocity.y -= gravity * delta
    elif Input.is_action_just_pressed("ui_accept"):
        velocity.y = jump_velocity

    move_and_slide()
''',
    "README_AR.md": '''# SALIH AI — قالب Godot 3D

مشروع بداية ثلاثي الأبعاد باستخدام Godot 4.x وGDScript. يحتوي أرضية ثلاثية الأبعاد ولاعباً كبسولياً قابلاً للحركة وكاميرا متابعة أساسية.

## التشغيل
1. ثبّت محرر Godot 4.
2. من Godot اختر Import وحدد `project.godot`.
3. افتح المشروع واضغط F5.

## التحكم
- الحركة: الأسهم الافتراضية.
- القفز: Space أو `ui_accept`.

## ملاحظات
هذا نموذج أولي بلا أصول فنية خارجية. يمكنك استبدال المجسمات البدائية بشخصيات وبيئات ثلاثية الأبعاد لاحقاً. فحص SALIH AI يتحقق من هيكل المشروع ومراجع الموارد، وليس من تشغيل المحرك.
''',
    ".gitignore": '''.godot/\n.import/\nexport.cfg\nexport_presets.cfg\n*.tmp\n''',
}


def _engine_version(binary: str | None) -> str | None:
    if not binary:
        return None
    try:
        result = subprocess.run(
            [binary, "--version"], capture_output=True, text=True, timeout=3, check=False
        )
        output = (result.stdout or result.stderr).strip().splitlines()
        return output[0][:80] if result.returncode == 0 and output else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def validate_game_workspace(project_path: Path, template: str) -> dict[str, Any]:
    """Perform static project-structure checks only; never run project code."""
    checks: list[dict[str, str | bool]] = []
    warnings: list[str] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    if template == "web-game":
        required = ["index.html", "style.css", "game.js"]
        missing = [name for name in required if not (project_path / name).is_file()]
        add("ملفات لعبة المتصفح", not missing, "كل الملفات الأساسية موجودة" if not missing else "الملفات الناقصة: " + ", ".join(missing))
        html = (project_path / "index.html").read_text(encoding="utf-8") if (project_path / "index.html").is_file() else ""
        js = (project_path / "game.js").read_text(encoding="utf-8") if (project_path / "game.js").is_file() else ""
        add("ربط ملفات CSS وJavaScript", 'style.css' in html and 'game.js' in html, "تم العثور على روابط الملفات" if 'style.css' in html and 'game.js' in html else "تحقق من روابط style.css وgame.js في index.html")
        add("وجود حلقة لعب", "requestAnimationFrame" in js, "تم العثور على requestAnimationFrame" if "requestAnimationFrame" in js else "لم يتم العثور على حلقة تحديث عبر requestAnimationFrame")
        warnings.append("هذا فحص ساكن للملفات، وليس اختباراً داخل متصفح فعلي.")
        return {"kind": "web-game", "engine": "Browser", "supported": True, "ok": all(bool(x["ok"]) for x in checks), "checks": checks, "warnings": warnings}

    if template not in {"godot-2d", "godot-3d"}:
        return {"kind": template, "engine": None, "supported": False, "ok": None, "checks": [], "warnings": ["هذا المشروع ليس من قوالب الألعاب المدعومة للفحص."]}

    config_path = project_path / "project.godot"
    scene_path = project_path / "scenes" / "main.tscn"
    scripts = sorted((project_path / "scripts").glob("*.gd")) if (project_path / "scripts").exists() else []
    config = config_path.read_text(encoding="utf-8") if config_path.is_file() else ""
    scene = scene_path.read_text(encoding="utf-8") if scene_path.is_file() else ""

    add("ملف إعدادات Godot", bool(config) and "config_version=5" in config, "project.godot موجود وبصيغة مشروع Godot 4" if config and "config_version=5" in config else "ملف project.godot مفقود أو غير مكتمل")
    main_match = re.search(r'^run/main_scene\s*=\s*"res://([^\"]+)"', config, re.MULTILINE)
    main_relative = main_match.group(1) if main_match else ""
    main_exists = bool(main_relative) and (project_path / main_relative).is_file()
    add("المشهد الرئيسي", main_exists, f"المشهد موجود: res://{main_relative}" if main_exists else "المشهد الرئيسي غير محدد أو الملف المشار إليه غير موجود")
    add("صيغة مشهد Godot", scene.startswith("[gd_scene") and "format=3" in scene.splitlines()[0], "ملف المشهد يستخدم صيغة Godot 4" if scene.startswith("[gd_scene") and "format=3" in scene.splitlines()[0] else "ملف المشهد غير موجود أو ترويسة المشهد غير صحيحة")

    references = re.findall(r'path="res://([^\"]+)"', scene)
    missing_refs = [ref for ref in references if not (project_path / ref).is_file()]
    add("مراجع الموارد الخارجية", not missing_refs, "كل مراجع الموارد موجودة" if not missing_refs else "مراجع مفقودة: " + ", ".join(missing_refs))
    declared_sub = set(re.findall(r'^\[sub_resource[^\]]*id="([^"]+)"\]', scene, re.MULTILINE))
    used_sub = set(re.findall(r'SubResource\("([^"]+)"\)', scene))
    missing_sub = sorted(used_sub - declared_sub)
    add("مراجع الموارد الداخلية", not missing_sub, "كل الموارد الداخلية معرفة" if not missing_sub else "موارد غير معرفة: " + ", ".join(missing_sub))
    declared_ext = set(re.findall(r'^\[ext_resource[^\]]*id="([^"]+)"\]', scene, re.MULTILINE))
    used_ext = set(re.findall(r'ExtResource\("([^"]+)"\)', scene))
    missing_ext = sorted(used_ext - declared_ext)
    add("مراجع السكربتات داخل المشهد", not missing_ext, "كل مراجع السكربتات معرفة" if not missing_ext else "مراجع سكربت غير معرفة: " + ", ".join(missing_ext))
    add("سكربتات GDScript", bool(scripts) and all(p.stat().st_size > 0 for p in scripts), f"تم العثور على {len(scripts)} سكربت" if scripts and all(p.stat().st_size > 0 for p in scripts) else "لا توجد سكربتات GDScript صالحة")
    if template == "godot-2d":
        add("إعدادات لعبة 2D", "2d/default_gravity" in config and "CharacterBody2D" in scene, "إعدادات الجاذبية ولاعب CharacterBody2D موجودة" if "2d/default_gravity" in config and "CharacterBody2D" in scene else "تحقق من إعدادات 2D ومشهد اللاعب")
    else:
        add("إعدادات لعبة 3D", "3d/default_gravity" in config and "CharacterBody3D" in scene, "إعدادات الجاذبية ولاعب CharacterBody3D موجودة" if "3d/default_gravity" in config and "CharacterBody3D" in scene else "تحقق من إعدادات 3D ومشهد اللاعب")

    godot_binary = shutil.which("godot") or shutil.which("godot4")
    version = _engine_version(godot_binary)
    if not version:
        warnings.append("محرك Godot غير مثبت في بيئة الفحص؛ لم يتم تشغيل اللعبة أو تحليل GDScript بالمحرك.")
    else:
        warnings.append(f"تم العثور على المحرك ({version})، لكن هذا الفحص لم يشغّل مشروعك.")
    warnings.append("النتيجة تفحص بنية الملفات ومراجع المشاهد فقط؛ افتح المشروع في Godot وشغّله قبل النشر.")
    return {
        "kind": template,
        "engine": "Godot 4",
        "engine_version": version,
        "supported": True,
        "ok": all(bool(item["ok"]) for item in checks),
        "checks": checks,
        "warnings": warnings,
    }

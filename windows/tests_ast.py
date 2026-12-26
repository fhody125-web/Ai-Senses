import numpy as np
import gateway


def check(condition, message):
    if not condition:
        raise AssertionError(message)


check(gateway.VIDEO_MAX_FRAMES >= 32, "video frame cap increased")
check(gateway.VIDEO_FPS >= 4, "video sampling fps increased")
check(gateway.VIDEO_WIDTH >= 1280, "video frame width increased")

pipeline = gateway.MediaPipeline()
filters = gateway._ast_mel_filters()
time_axis = np.arange(gateway.SAMPLE_RATE, dtype=np.float32) / gateway.SAMPLE_RATE
sine = (np.sin(2 * np.pi * 220 * time_axis) * 0.5).astype(np.float32)
features = gateway._ast_features(sine, filters, -4.2677393, 4.5689974)
check(features.shape == (1, 1024, 128), "AST feature shape")
check(np.isfinite(features).all(), "AST features are finite")

old_enabled = gateway.AST_ENABLED
try:
    gateway.AST_ENABLED = False
    pipeline._classify_yamnet = lambda segment: [{"label": "fallback", "score": 1.0}]
    check(pipeline._classify(sine)[0]["label"] == "fallback", "YAMNet fallback when AST is disabled")
finally:
    gateway.AST_ENABLED = old_enabled

if gateway.AST_MODEL_PATH.is_file():
    labels = pipeline._classify_ast(sine)
    print("AST_LABELS", labels)
    check(isinstance(labels, list) and len(labels) > 0, "AST classifier returns sound labels")

print("AST_UNIT_TESTS_PASS")

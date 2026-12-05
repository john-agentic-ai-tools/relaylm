from relaylm.config.loader import CONFIG_DIR, load_config, save_config


class TestSaveAndLoadConfig:
    def test_round_trip(self) -> None:
        config = {"version": 1, "container_runtime": "podman", "models": []}
        save_config(config)
        loaded = load_config()
        assert loaded == config

    def test_load_returns_dict(self) -> None:
        result = load_config()
        assert isinstance(result, dict)

    def test_save_creates_directory(self) -> None:
        config = {"version": 1}
        save_config(config)
        assert CONFIG_DIR.exists()

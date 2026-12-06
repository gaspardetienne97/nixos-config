"""Real-URL extraction tests. Not run in the Nix build (no network there):

    $(nix build --no-link --print-out-paths --impure --expr '(builtins.getFlake
      "/home/gaspard/nixos-config").nixosConfigurations.nixos.config
      .modules.knowledgeAgent.capture.package.networkTests')/bin/knowledge-tools-network-tests -v

The URLs are long-lived; if one dies, swap it for a similar page.
"""

import pytest

from knowledge_tools.extract_article import extract_article
from knowledge_tools.extract_pdf import extract_pdf
from knowledge_tools.extract_video import extract_video

pytestmark = pytest.mark.network


def test_article_paul_graham():
    out = extract_article("https://paulgraham.com/greatwork.html")
    assert "How to Do Great Work" in out["title"]
    assert out["meta"]["chars"] > 20_000
    assert "curiosity" in out["text"].lower()


def test_article_wikipedia():
    out = extract_article("https://en.wikipedia.org/wiki/Obsidian_(software)")
    assert "Obsidian" in out["title"]
    assert "markdown" in out["text"].lower()


def test_pdf_attention_paper():
    out = extract_pdf("https://arxiv.org/pdf/1706.03762")
    assert out["meta"]["pages"] >= 10
    assert "attention" in out["text"].lower()


def test_video_with_captions():
    # 3Blue1Brown, "But what is a neural network?": manual English captions, chapters.
    out = extract_video("https://www.youtube.com/watch?v=aircAruvnKk")
    assert out["meta"]["captions"] in ("manual", "automatic")
    assert out["meta"]["chapters"]
    assert "neuron" in out["text"].lower()
    # Rolling-caption de-duplication: no phrase should appear back-to-back.
    words = out["text"].split()
    triples = [tuple(words[i : i + 3]) for i in range(0, len(words) - 6, 3)]
    repeats = sum(triples[i] == triples[i + 1] for i in range(len(triples) - 1))
    assert repeats < len(triples) * 0.01

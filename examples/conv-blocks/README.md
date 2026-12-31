# conv-blocks

The blocks most small YOLO-style detectors are built from, for [vanilla](https://yixuanxu-ai.github.io/vanilla/).

| Block | What it does | Shape |
|---|---|---|
| `ConvBlock(in_ch, out_ch, kernel_size=3, stride=1)` | convolution, batch normalisation, SiLU | `stride=2` halves it |
| `Bottleneck(ch, shortcut=True)` | two ConvBlocks with the input added back | the same |
| `CSPBlock(in_ch, out_ch, n=1)` | half the channels through `n` Bottlenecks, half around ([CSPNet](https://arxiv.org/abs/1911.11929)) | the same size |
| `SPPF(in_ch, out_ch, k=5)` | three max-pools in a row, joined: small, medium and large surroundings | the same size |

## Use

```bash
blocks pull yixuanxu-ai/conv-blocks
```

```python
import vanilla
import vanilla.nn as nn
import vanilla.blocks as blocks


class Detector(nn.Model):
    def __init__(self):
        super().__init__(name="shapes", input=[3, 128, 128])
        self.backbone = nn.Sequential(
            blocks.ConvBlock(3, 16, stride=2),
            blocks.ConvBlock(16, 32, stride=2),
            blocks.CSPBlock(32, 32, n=1),
            blocks.ConvBlock(32, 64, stride=2),
            blocks.SPPF(64, 64),
        )
        self.head = nn.DetectionHead(in_ch=64)

    def forward(self, x):
        return self.head(self.backbone(x))


data = vanilla.data.load("vn:shapes")
model = Detector()
model.train(data.train, validation=data.val, epochs=30)
```

"""The blocks most small detectors are built from."""

import vanilla.blocks as blocks


class ConvBlock(blocks.nn.Block):
    """A convolution, batch normalisation and SiLU: the unit everything else is made of.

    ConvBlock(3, 16, stride=2) halves the picture and makes 16 channels."""

    def __init__(self, in_ch, out_ch, kernel_size=3, stride=1):
        super().__init__()
        self.conv = blocks.nn.Conv2D(in_ch, out_ch, kernel_size=kernel_size, stride=stride, bias=False)
        self.bn = blocks.nn.BatchNorm(out_ch)
        self.act = blocks.nn.SiLU()

    def forward(self, x):
        return self.act(self.bn(self.conv(x)))


class Bottleneck(blocks.nn.Block):
    """Two ConvBlocks with the input added back (a residual). Keeps the shape."""

    def __init__(self, ch, shortcut=True):
        super().__init__()
        self.a = ConvBlock(ch, ch, kernel_size=1)
        self.b = ConvBlock(ch, ch)
        self.shortcut = shortcut

    def forward(self, x):
        y = self.b(self.a(x))
        return x + y if self.shortcut else y


class CSPBlock(blocks.nn.Block):
    """Cross Stage Partial block (CSPNet, arXiv:1911.11929): half the channels go through `n` Bottlenecks,
    half go around them, and the two are joined. Cheaper than Bottlenecks on all the channels."""

    def __init__(self, in_ch, out_ch, n=1):
        super().__init__()
        mid = out_ch // 2
        self.split_a = ConvBlock(in_ch, mid, kernel_size=1)
        self.split_b = ConvBlock(in_ch, mid, kernel_size=1)
        self.blocks = blocks.nn.Sequential(*[Bottleneck(mid) for _ in range(n)])
        self.join = ConvBlock(2 * mid, out_ch, kernel_size=1)

    def forward(self, x):
        return self.join(blocks.nn.concat(self.blocks(self.split_a(x)), self.split_b(x)))


class SPPF(blocks.nn.Block):
    """Spatial pyramid pooling, fast: three 5x5 max-pools in a row, joined, so the next layer sees
    small, medium and large surroundings at once. Keeps the size; usually the last block of a backbone."""

    def __init__(self, in_ch, out_ch, k=5):
        super().__init__()
        mid = in_ch // 2
        self.reduce = ConvBlock(in_ch, mid, kernel_size=1)
        self.pool = blocks.nn.MaxPool2D(kernel_size=k, stride=1, padding="same")
        self.join = ConvBlock(4 * mid, out_ch, kernel_size=1)

    def forward(self, x):
        x = self.reduce(x)
        p1 = self.pool(x)
        p2 = self.pool(p1)
        p3 = self.pool(p2)
        return self.join(blocks.nn.concat(x, p1, p2, p3))

from doc_parser.enhancers.chart_extract import ChartExtractEnhancer
from doc_parser.enhancers.formula import FormulaEnhancer
from doc_parser.enhancers.image_caption import ImageCaptionEnhancer
from doc_parser.enhancers.image_ocr import ImageOcrEnhancer
from doc_parser.enhancers.image_vlm import ImageVlmEnhancer
from doc_parser.enhancers.table_struct import TableStructEnhancer
from doc_parser.enhancers.table_images import TableImageEnhancer

DEFAULT_ENHANCERS = [
    TableStructEnhancer(),
    ImageCaptionEnhancer(),
    ImageOcrEnhancer(),
    FormulaEnhancer(),
    ChartExtractEnhancer(),
    ImageVlmEnhancer(),
    TableImageEnhancer(),
]

__all__ = [
    "DEFAULT_ENHANCERS",
    "ChartExtractEnhancer",
    "FormulaEnhancer",
    "ImageCaptionEnhancer",
    "ImageOcrEnhancer",
    "ImageVlmEnhancer",
    "TableStructEnhancer",
    'TableImageEnhancer',
]

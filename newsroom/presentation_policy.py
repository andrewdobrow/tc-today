"""Narrow projection of the existing public photo-credit presentation policy.

This is intentionally not a general HTML equivalence rule. The real publisher
transform is checked against this implementation in the full-source smoke.
Archive provenance and gallery credit fields are not altered.
"""
import re

CREDIT_FIGCAPTION=re.compile(r'\s*<figcaption\b(?=[^>]*\bclass\s*=\s*["\'][^"\']*(?:img-credit|photo-credit)[^"\']*["\'])[^>]*>.*?</figcaption>',re.I|re.S)
PORTRAIT_PHOTO_SMALL=re.compile(r'\s*<small>\s*Photo:\s*.*?</small>',re.I|re.S)
CAPTION_ONLY_CREDIT=re.compile(r'\s*<div\b(?=[^>]*\bclass\s*=\s*["\'][^"\']*article-carousel-caption[^"\']*["\'])[^>]*>\s*(?:Photo|Image)\s*(?:credit)?\s*:\s*[^<]*</div>',re.I|re.S)

def public_hero(markup):
    return CAPTION_ONLY_CREDIT.sub("",PORTRAIT_PHOTO_SMALL.sub("",CREDIT_FIGCAPTION.sub("",markup)))

def hero_projection(lock,observed):
    # Only exact approved raw or exact publisher-cleaned variants are legal.
    # A different URL, alt text, caption or hero structure remains a conflict.
    accepted=lock["accepted"]
    if observed not in accepted and observed not in {public_hero(value) for value in accepted}:
        raise ValueError("Conflicting generated gallery/hero; editorial review required")
    return public_hero(lock["desired"])

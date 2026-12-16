from django.core.management.base import BaseCommand

from erp_backend import response_cache
from apps.store.catalog import setup


class Command(BaseCommand):
    help = ('Make the item categories match the UMA store category list (main + sub categories): create them, remove '
            'every other category, and move the items into them by their names. Shows what it would do; --apply does it.')

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--keep-items', action='store_true', help='do not move items between categories')

    def handle(self, *args, apply=False, keep_items=False, **kw):
        r = setup(apply=apply, move_items=not keep_items)
        self.stdout.write(f"categories to create: {r['make']}, kept / updated: {r['keep']}, removed: {r['remove']}")
        self.stdout.write(f"items moved: {r['move']} (no category found: {r['noCategory']})")
        if r['removeNames']:
            self.stdout.write('removed (first 40): ' + ', '.join(r['removeNames']))
        if apply:
            response_cache.tables_changed({'store_itemcategory', 'store_itemmaster', 'store_stockbalance'})
            self.stdout.write(self.style.SUCCESS('done'))
        else:
            self.stdout.write('nothing changed: run with --apply to do it')

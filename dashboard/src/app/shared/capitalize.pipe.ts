import { Pipe, PipeTransform } from '@angular/core';
import { capitalizeFirst } from '../ranking';

/** Display-only: capitalizes the first letter. The underlying data is unchanged. */
@Pipe({ name: 'capitalize' })
export class CapitalizePipe implements PipeTransform {
  transform(value: string | null | undefined): string {
    return capitalizeFirst(value);
  }
}

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('queuemanagement', '0010_queuewaittrainingrecord'),
    ]

    operations = [
        migrations.AddField(
            model_name='queuewaittrainingrecord',
            name='predicted_wait_minutes',
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=10,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name='queuewaittrainingrecord',
            name='prediction_source',
            field=models.CharField(
                choices=[
                    ('random_forest', 'Random Forest'),
                    ('fixed_fallback', 'Fixed estimate fallback'),
                ],
                default='fixed_fallback',
                max_length=20,
            ),
        ),
    ]
